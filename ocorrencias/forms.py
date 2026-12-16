from django import forms

from .models import Categoria, Ocorrencia


class OcorrenciaForm(forms.ModelForm):
    class Meta:
        model = Ocorrencia
        fields = ["categoria", "descricao", "bairro", "latitude", "longitude", "prioridade"]
        widgets = {
            "descricao": forms.Textarea(attrs={"rows": 4, "placeholder": "Descreva o problema com pontos de referência"}),
            "bairro": forms.TextInput(attrs={"placeholder": "Ex.: Centro"}),
            "latitude": forms.NumberInput(attrs={"step": "any", "placeholder": "-27.5954"}),
            "longitude": forms.NumberInput(attrs={"step": "any", "placeholder": "-48.5480"}),
            "prioridade": forms.NumberInput(attrs={"min": 1, "max": 5, "placeholder": "1 a 5 (opcional)"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["categoria"].queryset = Categoria.objects.all()
        self.fields["categoria"].empty_label = "Selecione a categoria"
        self.fields["prioridade"].required = False

    def clean_descricao(self):
        valor = (self.cleaned_data.get("descricao") or "").strip()
        if len(valor) < 10:
            raise forms.ValidationError("Descreva com ao menos 10 caracteres.")
        return valor

    def clean_latitude(self):
        valor = self.cleaned_data.get("latitude")
        if valor is None or not -90 <= valor <= 90:
            raise forms.ValidationError("Latitude deve estar entre -90 e 90.")
        return valor

    def clean_longitude(self):
        valor = self.cleaned_data.get("longitude")
        if valor is None or not -180 <= valor <= 180:
            raise forms.ValidationError("Longitude deve estar entre -180 e 180.")
        return valor
