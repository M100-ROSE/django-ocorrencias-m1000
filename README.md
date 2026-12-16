# django-ocorrencias-m1000

Sistema de **zeladoria urbana** para registrar e triar ocorrências na cidade (buracos, iluminação, lixo, sinalização). O foco não é CRUD: o valor está em **deduplicação por proximidade**, **SLA por categoria em dias úteis** e **fluxo de triagem com transições controladas**.

- **Stack:** Python 3.14.6 + Django 6.1.4 + SQLite, templates Django com CSS inline (sem build, sem dependências de frontend).
- **Tema:** escuro (`#0c0c0c`) com amarelo (`#ffc61a`).
- **Testes:** 78 testes com o runner do Django (`manage.py test`), todos verdes.
- **API:** JSON com `JsonResponse` puro, sem DRF.

---

## O que faz

| Área | Comportamento |
|---|---|
| Registro | Protocolo sequencial por ano (`OC-2026-0001`, `OC-2026-0002`, …), prazo de SLA calculado em dias úteis a partir da criação. |
| Deduplicação | Ao criar, procura ocorrência **da mesma categoria**, ainda aberta/em análise, num raio de **300 m** (Haversine, raio da Terra 6371 km). Se achar, a nova é gravada com status `duplicada` e `duplicadaDe` apontando para a original — **não vira trabalho novo**. |
| SLA / situação | `prazo_sla` soma dias úteis (seg–sex, pulando feriados opcionais). A situação exibida é derivada: `resolvida`, `duplicada`, `vencida`, `urgente` (vence em ≤ 2 dias úteis) ou `no prazo`. |
| Triagem | `aberta → em_analise → resolvida`; `aberta → resolvida` direto. `duplicada` só é atribuída pelo fluxo de deduplicação. Resolver exige `resolvidaEm` e falha com **409** se a ocorrência já estiver em status final. |
| Histórico | Toda mudança de status gera linha em `HistoricoStatus` (de, para, quando, observação). |
| Web | Lista com filtros e badge de situação, detalhe com histórico, formulário de nova ocorrência com CSRF e mensagens, resumo com totais. |
| API | Consulta, criação, triagem, resolução, resumo e lista de duplicatas com distância em metros. |

---

## Regras de negócio (com exemplos)

As regras puras ficam em [`ocorrencias/dominio.py`](ocorrencias/dominio.py) e não importam Django — são testáveis sem banco e sem HTTP. A orquestração (persistência, protocolo, histórico) fica em [`ocorrencias/servicos.py`](ocorrencias/servicos.py).

### 1. Deduplicação por proximidade — `encontrar_duplicata(nova, existentes, raio_m=300)`

- Compara com `haversine_km` (raio 6371,0 km) — distância em metros = km × 1000.
- Critérios para ser candidata: **mesma categoria**, status **não final** (`aberta` ou `em_analise`) e distância **≤ raio_m**.
- Vence a **mais próxima**; em empate (tolerância de 1e-6 m para não depender de ruído de ponto flutuante) vence o **menor `id`**, ou seja, a mais antiga.
- **Decisão documentada:** uma ocorrência `duplicada` **não** serve de origem para outra duplicata (evita encadeamento `C → B → A`). O status `duplicada` torna a ocorrência não-final para efeito de fluxo, mas ela é excluída da busca de candidatas.

Exemplo: Buraco em `(-27.5969, -48.5495)`. Chega outro Buraco em `(-27.5971, -48.5498)` → ~37 m → dentro de 300 m → **duplicata**, `duplicadaDe = original`. Se fosse um ponto a ~1,1 km, ou categoria `Lixo`, ou a original já estivesse `resolvida`, a nova entra como `aberta`.

### 2. SLA em dias úteis — `prazo_sla(criada_em, sla_dias_uteis, feriados=[])`

- Soma N dias úteis (seg–sex), pulando sábados, domingos e feriados (`"YYYY-MM-DD"`, `date` ou `datetime`). O dia da criação não conta.
- Exemplos:
  - criada sexta 18/12/2026, SLA 1 → segunda 21/12/2026;
  - mesma data com feriado em 21/12 → terça 22/12/2026;
  - criada quarta 16/12/2026, SLA 10 → quarta 30/12/2026;
  - SLA 0 → mesmo dia.
- SLA por categoria no seed: Buraco 10, Iluminação 5, Lixo 2, Sinalização 7.
- Configuração: `RAIO_DUPLICATA_M` e `DIAS_URGENTE` em `config/settings.py`; feriados opcionais via `settings.FERIADOS`.

### 3. Situação — `situacao(ocorrencia, agora, feriados=[])`

Precedência: `resolvida` → `duplicada` → hoje > prazo → `vencida`; ≤ 2 dias úteis até o prazo → `urgente`; senão → `no prazo`. "Dias úteis até o prazo" conta dias úteis estritamente após hoje até o prazo (inclusive), então no próprio dia do prazo a ocorrência é `urgente`.

### 4. Transições de status

```
aberta ──► em_analise ──► resolvida
   │                          ▲
   └──────────────────────────┘
aberta | em_analise ──(somente dedupe)──► duplicada
resolvida, duplicada: finais (nada sai)
```

| De | Para | Permitido? |
|---|---|---|
| aberta | em_analise | sim (triagem) |
| aberta | resolvida | sim (resolução direta) |
| em_analise | resolvida | sim |
| em_analise | aberta | **não** (409) |
| qualquer não-final | duplicada | **só via deduplicação** (triagem manual retorna 409) |
| resolvida / duplicada | qualquer | **não** (409) |
| X | X | **não** (409 — "já está com status") |

Resolução: `POST /api/ocorrencias/<protocolo>/resolver` aceita `{"resolvidaEm": "<ISO 8601>"}` opcional; sem o campo usa o instante atual. Datas futuras ou anteriores à criação são rejeitadas com 400. `resolvidaEm` é sempre gravado.

---

## Rotas web

| Método | Rota | Descrição |
|---|---|---|
| GET | `/` | Lista ocorrências com badge de situação. Filtros: `?status=&categoria=&bairro=&busca=` (`categoria` aceita id ou nome; `busca` procura em protocolo, bairro e descrição). |
| GET | `/ocorrencias/<protocolo>/` | Detalhe: categoria, equipe, bairro, latitude/longitude, prioridade, datas, prazo SLA, situação, descrição, histórico de status, duplicatas que apontam para ela e distância da original (se for duplicata). 404 se não existir. |
| GET/POST | `/nova` | Formulário com CSRF. POST válido redireciona ao detalhe com mensagem de sucesso (protocolo + prazo) ou aviso `Possível duplicata de OC-... (N m de distância)...`; inválido reexibe erros. |
| GET | `/resumo` | Totais por status, categoria e bairro; vencidas; duplicadas evitadas; tempo médio de resolução. |

## Rotas da API (`/api`)

| Método | Rota | Respostas |
|---|---|---|
| GET | `/api/saude` | 200 `{status, servico, hora, totalOcorrencias, totalCategorias}` |
| GET | `/api/ocorrencias?status=&categoria=&bairro=&busca=` | 200 `{total, itens: [...]}` |
| GET | `/api/ocorrencias/<protocolo>` | 200 (inclui `historico` e, se duplicata, `duplicata: {original, distanciaM}`) / 404 |
| POST | `/api/ocorrencias` | 201 (inclui `duplicata: {detectada, original, distanciaM}`) / 400 |
| POST | `/api/ocorrencias/<protocolo>/triagem` | 200 / 404 / 409 |
| POST | `/api/ocorrencias/<protocolo>/resolver` | 200 / 400 / 404 / 409 |
| GET | `/api/resumo` | 200 `{total, por_status, por_categoria, por_bairro, vencidas, duplicadas_evitadas, resolvidas, tempo_medio_resolucao_dias}` |
| GET | `/api/duplicatas` | 200 `{total, itens: [{protocolo, original, categoria, bairro, distancia_m, criadaEm}]}` |

Corpo de criação aceito: `categoria` (id ou nome), `descricao` (mín. 10, máx. 2000 caracteres), `bairro`, `latitude` (−90..90), `longitude` (−180..180), `prioridade` (1..5, opcional). Erros: `{"erro": "..."}` com 400; conflitos de status com 409. Os POST da API são `csrf_exempt` (API JSON sem sessão); as rotas web mantêm CSRF.

### Curls reais (executados contra `runserver`)

Servidor: `.venv\Scripts\python manage.py runserver 127.0.0.1:8000` (na validação usei a porta 8795). Em **bash/cmd** as aspas funcionam como abaixo; no **PowerShell 5.1** veja a seção "Problemas e soluções" (use `--data-binary @arquivo.json`).

```bash
# Saúde
curl -s http://127.0.0.1:8000/api/saude
# {"status": "ok", "servico": "ocorrencias-m1000", "hora": "2026-12-16T12:38:27.635897-03:00", "totalOcorrencias": 8, "totalCategorias": 4}

# Lista filtrada
curl -s "http://127.0.0.1:8000/api/ocorrencias?status=aberta&bairro=Centro"
# {"total": 1, "itens": [{"protocolo": "OC-2026-0001", "categoria": {"id": 1, "nome": "Buraco"}, ..., "status": "aberta", "situacao": "urgente", ..., "prazoSla": "2026-12-18", ...}]}

# Criar (201)
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias -H "Content-Type: application/json" -d '{
  "categoria": "Buraco",
  "descricao": "Buraco novo aberto na esquina da rua principal, fundo demais.",
  "bairro": "Coqueiros", "latitude": -27.6001, "longitude": -48.5601
}'
# {"protocolo": "OC-2026-0009", ..., "status": "aberta", "situacao": "no prazo", "prazoSla": "2026-12-30", "duplicadaDe": null, "duplicata": {"detectada": false, "original": null, "distanciaM": null}}   [HTTP 201]

# Criar quase no mesmo ponto (~15 m), mesma categoria -> dedupe (201, status duplicada)
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias -H "Content-Type: application/json" -d '{
  "categoria": "Buraco",
  "descricao": "Outro buraco na esquina da rua principal, visto hoje.",
  "bairro": "Coqueiros", "latitude": -27.6002, "longitude": -48.5602
}'
# {"protocolo": "OC-2026-0010", ..., "status": "duplicada", "situacao": "duplicada", "duplicadaDe": "OC-2026-0009", "duplicata": {"detectada": true, "original": "OC-2026-0009", "distanciaM": 14.9}}   [HTTP 201]

# Deduplicação na prática: criar duas próximas já mostra o aviso acima. Não existe endpoint /simular-duplicata.

# Triagem (200) e repetição (409)
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias/OC-2026-0009/triagem
# {"protocolo": "OC-2026-0009", ..., "status": "em_analise", ...}   [HTTP 200]
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias/OC-2026-0009/triagem
# {"erro": "Ocorrência já está com status 'em_analise'."}   [HTTP 409]

# Triagem em duplicada (409)
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias/OC-2026-0010/triagem
# {"erro": "Ocorrência em status final 'duplicada' não pode mudar para 'em_analise'."}   [HTTP 409]

# Resolver (200) e repetir (409)
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias/OC-2026-0009/resolver
# {"protocolo": "OC-2026-0009", ..., "status": "resolvida", "situacao": "resolvida", "resolvidaEm": "2026-12-16T12:40:15.222176-03:00", ...}   [HTTP 200]
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias/OC-2026-0009/resolver
# {"erro": "Ocorrência já está com status 'resolvida'."}   [HTTP 409]

# Resolver informando data
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias/OC-2026-0011/resolver -H "Content-Type: application/json" -d '{"resolvidaEm": "2026-12-16T10:00:00-03:00"}'

# 400 de validação
curl -s -X POST http://127.0.0.1:8000/api/ocorrencias -H "Content-Type: application/json" -d '{"categoria":"Buraco","descricao":"curta","bairro":"Centro","latitude":999,"longitude":0}'
# {"erro": "Descrição deve ter ao menos 10 caracteres."}   [HTTP 400]

# 404
curl -s http://127.0.0.1:8000/api/ocorrencias/OC-2026-9999
# {"erro": "Ocorrência OC-2026-9999 não encontrada."}   [HTTP 404]

# Duplicatas com distância em metros
curl -s http://127.0.0.1:8000/api/duplicatas
# {"total": 2, "itens": [{"protocolo": "OC-2026-0010", "original": "OC-2026-0009", "categoria": "Buraco", "bairro": "Coqueiros", "distancia_m": 14.9, "criadaEm": "2026-12-16T12:40:12.014802-03:00"}, {"protocolo": "OC-2026-0008", "original": "OC-2026-0001", "categoria": "Buraco", "bairro": "Centro", "distancia_m": 37.0, "criadaEm": "2026-12-16T12:34:12.733025-03:00"}]}

# Resumo
curl -s http://127.0.0.1:8000/api/resumo
# {"total": 10, "por_status": {"aberta": 5, "duplicada": 2, "em_analise": 1, "resolvida": 2}, "por_categoria": [{"categoria": "Buraco", "total": 6}, ...], "por_bairro": [{"bairro": "Centro", "total": 2}, ...], "vencidas": 1, "duplicadas_evitadas": 2, "resolvidas": 2, "tempo_medio_resolucao_dias": 1.0}
```

Exemplo de POST web com CSRF (via cookie + token, como o navegador faz):

```bash
curl -s -c cj.txt http://127.0.0.1:8000/nova > nova.html
TOKEN=$(grep -o 'name="csrfmiddlewaretoken" value="[^"]*"' nova.html | sed 's/.*value="//;s/"//')
curl -s -L -b cj.txt -c cj.txt -H "Referer: http://127.0.0.1:8000/nova" \
  --data-urlencode "csrfmiddlewaretoken=$TOKEN" --data-urlencode "categoria=2" \
  --data-urlencode "descricao=Poste apagado na rua das flores perto do mercado" \
  --data-urlencode "bairro=Coqueiros" --data-urlencode "latitude=-27.6005" \
  --data-urlencode "longitude=-48.5606" http://127.0.0.1:8000/nova
# [HTTP 200] final=.../ocorrencias/OC-2026-0013/
# msg[success]: Ocorrência OC-2026-0013 registrada. Prazo SLA: 23/12/2026.
```

Sem token (ou sem cookie) o POST em `/nova` retorna **403** — verificado em teste (`Client(enforce_csrf_checks=True)`).

---

## Como rodar

Requisitos: Python 3.14 (testado com 3.14.6). No Windows:

```powershell
cd C:\Users\kaike\Desktop\django-ocorrencias-m1000
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt      # Django==6.1.4
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py seed                # 4 categorias + 8 ocorrências (use --force para repopular)
.\.venv\Scripts\python manage.py runserver
.\.venv\Scripts\python manage.py test
```

Depois abra `http://127.0.0.1:8000/`.

### Seed

`python manage.py seed --force` cria 4 categorias (Buraco 10, Iluminação 5, Lixo 2, Sinalização 7 dias úteis) e 8 ocorrências em bairros de Florianópolis (Centro, Trindade, Lagoa da Conceição, Campeche, Canasvieiras, Ingleses, Saco dos Limões), com datas relativas ao momento da execução. A 8ª é propositalmente a ~37 m da 1ª, mesma categoria, para demonstrar a deduplicação. Sem `--force`, o comando não apaga dados existentes. Saída real:

```
Categorias criadas: 4
  OC-2026-0001 [aberta] Buraco / Centro
  OC-2026-0002 [aberta] Buraco / Trindade
  OC-2026-0003 [aberta] Iluminação / Lagoa da Conceição
  OC-2026-0004 [aberta] Lixo / Campeche
  OC-2026-0005 [aberta] Sinalização / Canasvieiras
  OC-2026-0006 [aberta] Buraco / Ingleses
  OC-2026-0007 [aberta] Lixo / Saco dos Limões
  OC-2026-0008 [duplicada] Buraco / Centro
8 ocorrências criadas.
```

---

## Estrutura

```
django-ocorrencias-m1000/
├── manage.py
├── requirements.txt          # Django==6.1.4
├── README.md
├── .gitignore                # .venv/, __pycache__/, *.pyc, db.sqlite3, .env
├── config/
│   ├── settings.py           # RAIO_DUPLICATA_M, DIAS_URGENTE, MESSAGE_STORAGE, TIME_ZONE
│   ├── urls.py
│   └── wsgi.py
└── ocorrencias/
    ├── dominio.py            # regras puras: haversine, dedupe, prazo_sla, situacao, transições
    ├── servicos.py           # persistência: criar (protocolo+SLA+dedupe), triar, resolver, resumo, duplicatas
    ├── models.py             # Categoria, Ocorrencia, HistoricoStatus
    ├── forms.py              # OcorrenciaForm (validação web)
    ├── views.py              # home, detalhe, nova, resumo (templates)
    ├── api.py                # JsonResponse puro: saude, ocorrencias, triagem, resolver, resumo, duplicatas
    ├── urls.py
    ├── management/commands/seed.py
    ├── migrations/0001_initial.py
    ├── templates/ocorrencias/
    │   ├── base.html         # tema escuro/amarelo, CSS inline, responsivo, mensagens
    │   ├── home.html
    │   ├── detalhe.html
    │   ├── nova.html
    │   └── resumo.html
    └── tests/
        ├── test_dominio.py   # 33 testes puros (sem banco, sem HTTP)
        ├── test_api.py       # 31 testes de API
        └── test_web.py       # 14 testes de web (inclui CSRF real e escape de HTML)
```

---

## Testes — saída real

`.\.venv\Scripts\python manage.py test` (execução final, após todos os ajustes):

```
Found 78 test(s).
System check identified no issues (0 silenced).
..............................................................................
----------------------------------------------------------------------
Ran 78 tests in 3.812s

OK
```

Distribuição: `test_dominio.py` 33, `test_api.py` 31, `test_web.py` 14.

Cobertura pedida × onde está:

- Haversine (mesmo ponto = 0; ~111 km por grau de latitude) → `HaversineTests`
- Dedupe: dentro do raio, fora do raio, categoria diferente, original resolvida, duplicada não gera encadeamento, mais próxima, empate pelo id mais antigo, limite do raio → `DeduplicacaoTests`
- SLA pulando fim de semana e feriado, SLA 0, 10 dias úteis, negativo → `SlaTests`
- Situação vencida/urgente/no prazo/resolvida/duplicada, no dia do prazo, `date` e `datetime` → `SituacaoTests`
- Transições válidas/inválidas, `duplicada` só via dedupe → `TransicaoTests`
- API: 201, duplicata detectada, fora do raio, categoria diferente, original resolvida, 400 (categoria, lat, lon, descrição, bairro, prioridade, JSON), 404, triagem 200/409/404, resolver 200/409/400, resumo, vencidas, tempo médio, duplicatas → `test_api.py`
- Web: home 200, filtros, detalhe 200/404, nova GET/POST/erros, aviso de duplicata, CSRF sem token (403) e com token (302), escape de `<script>`, resumo → `test_web.py`

Determinismo de tempo: as funções puras recebem `agora`/`criada_em` por parâmetro; nos testes de API que dependem de "vencida", o `prazo_sla` é ajustado diretamente no banco. Nenhuma dependência extra (sem freezegun).

---

## Problemas e soluções

1. **Django 6.1.4 no Python 3.14.6.** `pip install django` resolveu `Django==6.1.4` sem erro de compilação nem aviso de incompatibilidade; `manage.py check` e os testes rodaram normalmente. Não foi necessário fixar versão anterior nem aplicar workaround. Para reprodutibilidade, `requirements.txt` fixa `Django==6.1.4` (a data de referência do ambiente é dez/2026).

2. **`MessageFailure: You cannot add messages without installing django.contrib.messages.middleware.MessageMiddleware`.** Os primeiros testes de POST em `/nova` estouraram (9 erros) porque o projeto não tinha `django.contrib.messages` instalado. Solução: adicionei `django.contrib.messages` a `INSTALLED_APPS`, `MessageMiddleware`, o context processor `messages` e `MESSAGE_STORAGE = CookieStorage` — sem `django.contrib.sessions`, já que o app não tem login e as mensagens vão em cookie (mais leve).

3. **`@require_http_methods` anulava o `@csrf_exempt` da API.** Com `@require_http_methods` por fora e `@csrf_exempt` por dentro, o wrapper externo não tinha o atributo `csrf_exempt`, então o middleware CSRF continuaria exigindo token nos POSTs JSON (`curl` tomaria 403). Solução: inverter a ordem — `@csrf_exempt` como decorador mais externo nos POSTs de `/api`. Os testes com o `Client` padrão não pegam isso (ele desliga CSRF), por isso conferi com `runserver` + `curl`.

4. **`POST /api/ocorrencias/<protocolo>/resolver` sem corpo devolvia 400 "JSON inválido".** O `Client` de teste, ao ser chamado como `post(url)` sem `content_type`, envia um corpo multipart (não vazio) que não é JSON. Além disso, um corpo só com espaços também quebrava o `json.loads`. Solução em duas partes: na API, `request.body.strip()` vazio passa a significar `{}`; nos testes, os POSTs JSON passaram a enviar explicitamente `"{}"` com `content_type="application/json"`. `curl -X POST` sem `-d` continua funcionando (corpo vazio).

5. **`curl` no PowerShell 5.1 corrompia o JSON.** `curl.exe -d '{"categoria":...}'` no PowerShell tem as aspas duplas internas removidas antes de chegar ao executável, e a API respondia `400 {"erro": "JSON inválido: Expecting property name enclosed in double quotes..."}`. Solução para os testes manuais: gravar o JSON num arquivo e usar `--data-binary "@corpo.json"`. Os exemplos do README usam sintaxe de bash/cmd, onde `-d '{...}'` funciona.

6. **Dedupe com `float`.** Dois pontos simétricos em relação ao novo (ex.: ±111,19 m em latitude) produzem distâncias que diferem na casa de 1e-12 km; comparar `dist_m < melhor_dist` diretamente poderia escolher a errada por ruído. Solução: tolerância de `1e-6` m — dentro dela, o desempate é pelo menor `id`. Também protegi o `asin(sqrt(a))` com `min(1.0, max(0.0, a))` contra `a` ligeiramente > 1 por arredondamento.

7. **Dia da criação em UTC vs. data local no SLA.** `criada_em` é *aware* (armazenado em UTC); uma ocorrência das 22h em `America/Sao_Paulo` é o dia seguinte em UTC, o que deslocaria o prazo em um dia. Solução: `servicos._agora_local()` converte para o fuso local (`America/Sao_Paulo`) antes de chamar `prazo_sla`, e a API/serialização também usa `timezone.localtime`. Datas "naive" enviadas em `resolvidaEm` são interpretadas no fuso corrente (`make_aware`).

8. **Falso overflow no mobile ao tirar screenshots com Edge headless.** Em `--window-size=390,...` o Edge no Windows não reduz a janela abaixo de ~500 px: o layout era calculado com ~500 px e a imagem saía cortada em 390 px, parecendo overflow. Confirmei com capturas em 600 px (dentro do breakpoint `max-width: 640px`) que filtros e tabela empilham corretamente. No caminho, ajustei o CSS de verdade: a tabela precisou de `display: block` em `table`/`tbody` no breakpoint (só `tr`/`td` não bastava) e os campos ganharam `width: 100%` + `min-width: 0` para não esticar o painel de filtros.

---

## Decisões e limitações (honestidade)

- **Deduplicação é por categoria + raio, sem janela temporal.** Duas ocorrências da mesma categoria a 10 m, mesmo com meses de diferença, ainda são deduplicadas se a original não foi finalizada. O enunciado não pedia janela de tempo; os dados do seed têm todos a mesma data-base.
- **Protocolo sequencial** é gerado por `max(protocolo)` do ano + 1 dentro de `transaction.atomic()` com até 5 tentativas em caso de `IntegrityError` na constraint `unique`. Em SQLite com escrita concorrente pesada pode haver colisão; o retry cobre, mas não há lock explícito de contador.
- **Tempo médio de resolução** usa `resolvida_em - criada_em` em dias corridos (com casas decimais), não em dias úteis; retorna `null` quando não há resolvidas.
- **Feriados:** a lista de feriados é opcional e vazia por padrão (configurável em `settings.FERIADOS`); o seed não usa feriados.
- **API sem autenticação e com `csrf_exempt`**, adequada a um ambiente de demonstração local; `SECRET_KEY` e `DEBUG=True` são de desenvolvimento.
- **Sem mapa e sem JavaScript**: o detalhe mostra latitude/longitude em texto; a interface é 100% HTML+CSS inline, sem build e sem dependências de frontend.
- **`db.sqlite3` não é versionado**; rode `migrate` e `seed` após clonar.
