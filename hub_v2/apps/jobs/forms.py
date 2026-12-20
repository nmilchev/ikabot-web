"""
Forms for job creation — dynamic form builder based on ACTION_CATALOG schemas.
"""

import json

from django import forms
from django.utils.translation import get_language

from apps.accounts.models import Account, GameAccount
from core.contracts import (
    ACTION_CATALOG,
    BUILDING_CATALOG,
    DONATION_CHOICES,
    FIELD_BOOL,
    FIELD_BUILDING_SELECT,
    FIELD_CHOICE,
    FIELD_CITY_SELECT,
    FIELD_DONATION_TYPE,
    FIELD_INT,
    FIELD_RESOURCE_TYPE,
    FIELD_STR,
    RESOURCE_CHOICES,
    TRANSPORT_LOAD_CHOICES,
)


_EN_ACTION_TEXT = {
    "Selecione...": "Select...",
    "Cidade": "City",
    "Cidades": "Cities",
    "Cidade do bônus": "Bonus city",
    "Cidade de origem": "Source city",
    "Cidade de partida": "Departure city",
    "Cidade compradora": "Buyer city",
    "Cidade Compradora": "Buyer city",
    "Cidade vendedora": "Seller city",
    "Cidade Vendedora (ID)": "Seller city (ID)",
    "Cidade compradora (com Branch Office)": "Buyer city (with Branch Office)",
    "Cidade que vende (com mercado)": "Selling city (with market)",
    "Cidade do comprador (ID)": "Buyer city (ID)",
    "Cidade que ataca em cada ilha (JSON)": "City attacking on each island (JSON)",
    "Cidade (com Mercado Negro)": "City (with Black Market)",
    "Cidade (com Branch Office)": "City (with Branch Office)",
    "Cidade afetada": "Affected city",
    "Cidades para varrer": "Cities to scan",
    "Cidades participantes": "Participating cities",
    "Edifício": "Building",
    "Edifícios": "Buildings",
    "Tipo de edifício": "Building type",
    "Nível alvo": "Target level",
    "Nível": "Level",
    "Ilha alvo": "Target island",
    "Posição na ilha": "Position on island",
    "Coordenada X": "X coordinate",
    "Coordenada Y": "Y coordinate",
    "Colônia alvo": "Target colony",
    "Recursos": "Resources",
    "Recurso": "Resource",
    "Recursos a distribuir": "Resources to distribute",
    "Madeira": "Wood",
    "Madeira extra": "Extra wood",
    "Vinho": "Wine",
    "Vinho extra": "Extra wine",
    "Mármore": "Marble",
    "Mármore extra": "Extra marble",
    "Cristal": "Crystal",
    "Cristal extra": "Extra crystal",
    "Enxofre": "Sulfur",
    "Enxofre extra": "Extra sulfur",
    "Quantidade": "Quantity",
    "Quantidade desejada": "Desired quantity",
    "Preço por unidade": "Price per unit",
    "Preço máximo por unidade": "Maximum price per unit",
    "Preço mínimo por unidade": "Minimum price per unit",
    "Tipo de unidade": "Unit type",
    "ID da unidade": "Unit ID",
    "Método de cálculo": "Calculation method",
    "Valor do método": "Method value",
    "Modo do alvo": "Target mode",
    "Valor do alvo": "Target value",
    "Intervalo base (min)": "Base interval (min)",
    "Intervalo (min)": "Interval (min)",
    "Atraso aleatório máximo (min)": "Maximum random delay (min)",
    "Parar no nível": "Stop at level",
    "Prioridade do plano": "Plan priority",
    "Pesquisa econômica": "Research reduction",
    "Modificador de tempo": "Time modifier",
    "Transportar recursos automaticamente": "Transport resources automatically",
    "Reserva de cidadãos": "Citizen reserve",
    "Reserva de favor": "Favor reserve",
    "Ativar modo férias": "Enable vacation mode",
    "Simulação (não envia nada)": "Dry run (send nothing)",
    "Vendedor (informativo)": "Seller (informational)",
    "Comprador (informativo)": "Buyer (informational)",
    "Destinos da doação": "Donation destinations",
    "Doação": "Donation",
    "Enviar saqueadores após vitória": "Send plunderers after victory",
    "Modo de tropas": "Troop mode",
    "Tropas personalizadas (JSON)": "Custom troops (JSON)",
    "Fase de saque (enviar saqueadores após vitória)": "Plunder phase (send plunderers after victory)",
    "Selecione floresta, bem comercial ou ambos.": "Select forest, luxury good, or both.",
    "Vazio = todas as cidades": "Empty = all cities",
    "Vazio = primeira cidade": "Empty = first city",
    "Vazio = infinito": "Empty = unlimited",
    "Quantidade fixa": "Fixed quantity",
    "% do máximo": "% of maximum",
    "Todas (frotas e tropas)": "All (fleets and troops)",
    "Frotas": "Fleets",
    "Tropas": "Troops",
}


def _english_action_text(value):
    """Translate action-catalog labels without changing the catalog's data contract."""
    if not isinstance(value, str) or not (get_language() or "pt").lower().startswith("en"):
        return value
    if value in _EN_ACTION_TEXT:
        return _EN_ACTION_TEXT[value]
    translated = value
    for source, target in sorted(_EN_ACTION_TEXT.items(), key=lambda item: len(item[0]), reverse=True):
        translated = translated.replace(source, target)
    return translated


def _english_field_def(field_def):
    if not (get_language() or "pt").lower().startswith("en"):
        return field_def
    translated = dict(field_def)
    for key in ("label", "help", "placeholder"):
        if key in translated:
            translated[key] = _english_action_text(translated[key])
    if translated.get("choices"):
        translated["choices"] = [
            (choice[0], _english_action_text(choice[1])) for choice in translated["choices"]
        ]
    return translated


class JobCreateForm(forms.Form):
    """
    Dynamic form that builds fields from an action's input schema.
    Also handles GameAccount + action selection.
    """

    game_account = forms.UUIDField(widget=forms.HiddenInput())
    action_code = forms.IntegerField(widget=forms.HiddenInput())

    def __init__(self, *args, action_code=None, game_account=None, cities=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.action_meta = ACTION_CATALOG.get(action_code, {})
        self.game_account_obj = game_account
        self.cities = cities or []
        self.selected_city_id = self._extract_selected_city_id()

        # Build dynamic fields from schema
        for field_def in self.action_meta.get("inputs", []):
            field_def = _english_field_def(field_def)
            field = self._build_field(field_def)
            if field:
                self.fields[field_def["key"]] = field

        if action_code == 703:
            from apps.game.alliance_sync import ICONS, allowed, info, offices
            self.embassy = info(game_account)
            self.offices = offices(self.embassy)
            self.consultations = []
            # Not read yet: offer every consultation; the first run reads the Embassy and skips what is not allowed.
            self.unknown = not self.embassy.get("tag")
            offered = list(ICONS) if self.unknown else allowed(self.embassy)
            for name, icon in ICONS.items():
                if name not in offered:
                    self.fields.pop(name, None)
                    continue
                self.fields[name + "_minutes"] = forms.IntegerField(
                    required=False, min_value=1, max_value=525600,
                    widget=forms.NumberInput(attrs={
                        "class": "form-input",
                        "placeholder": "Minutes" if (get_language() or "pt").lower().startswith("en") else "Minutos",
                    }))

                self.consultations.append((self[name], icon, self[name + "_minutes"]))

    def clean(self):
        data = super().clean()
        if not hasattr(self, "consultations"):
            return data
        from apps.game.alliance_sync import VIEWS
        enabled = False
        for key in VIEWS:
            if key not in self.fields:
                if self.data.get(key) not in (None, "", "off"):
                    raise forms.ValidationError("Permissão indisponível. Verifique novamente a Embaixada.")
                data[key] = "off"
                continue
            value = data.get(key) or "off"
            data[key] = value
            enabled |= value != "off"
            if value == "custom" and not data.get(key + "_minutes"):
                self.add_error(key + "_minutes", "Informe o intervalo em minutos.")
            if value != "custom":
                data.pop(key + "_minutes", None)
        if not enabled:
            raise forms.ValidationError("Ative pelo menos uma consulta disponível.")
        own = getattr(getattr(self.game_account_obj, "snapshot", None), "base_snapshot", None) or {}
        data["alliance_tag"] = self.embassy.get("tag") or str((own.get("alliance") or {}).get("tag") or "").strip("[]")
        data["alliance_id"] = self.embassy.get("id") or str((own.get("alliance") or {}).get("id") or "")
        return data

    def _extract_selected_city_id(self):
        raw = None
        if self.is_bound:
            raw = self.data.get("city")
        elif isinstance(self.initial, dict):
            raw = self.initial.get("city")
        return str(raw).strip() if raw not in (None, "") else ""

    def _get_city_buildings(self):
        selected = self.selected_city_id
        if not selected:
            return []
        for city in self.cities:
            if str(city.get("id")) != selected:
                continue
            buildings = city.get("buildings") or []
            out = []
            for item in buildings:
                building_id = str(item.get("building") or "").strip()
                if not building_id or building_id == "empty":
                    continue
                out.append({
                    "position": int(item.get("position", 0) or 0),
                    "building": building_id,
                    "level": int(item.get("level", 0) or 0),
                })
            return out
        return []

    def _build_field(self, field_def):
        """Create a Django form field from a schema field definition."""
        ftype = field_def["type"]
        label = field_def.get("label", field_def["key"])
        required = field_def.get("required", False)
        help_text = field_def.get("help", "")
        placeholder = field_def.get("placeholder", "")

        base_attrs = {"class": "form-input", "placeholder": placeholder}

        if ftype == FIELD_INT:
            attrs = {**base_attrs}
            if "min" in field_def:
                attrs["min"] = field_def["min"]
            if "max" in field_def:
                attrs["max"] = field_def["max"]
            return forms.IntegerField(
                label=label,
                required=required,
                help_text=help_text,
                widget=forms.NumberInput(attrs=attrs),
                min_value=field_def.get("min"),
                max_value=field_def.get("max"),
                initial=field_def.get("default"),
            )

        if ftype == FIELD_STR:
            if field_def.get("textarea"):
                widget = forms.Textarea(attrs={**base_attrs, "rows": field_def.get("rows", 4)})
            else:
                widget = forms.TextInput(attrs=base_attrs)
            return forms.CharField(
                label=label,
                required=required,
                help_text=help_text,
                widget=widget,
                initial=field_def.get("default", ""),
            )

        if ftype == FIELD_BOOL:
            return forms.BooleanField(
                label=label,
                required=False,
                initial=field_def.get("default", False),
                help_text=help_text,
                widget=forms.CheckboxInput(attrs={"class": "form-checkbox"}),
            )

        if ftype == FIELD_CITY_SELECT:
            multiple = field_def.get("multiple", False)
            choices = [(c.get("id", i), c.get("name", f"Cidade {i+1}")) for i, c in enumerate(self.cities)]
            if multiple:
                return forms.MultipleChoiceField(
                    label=label,
                    required=required,
                    choices=choices,
                    help_text=help_text,
                    widget=forms.CheckboxSelectMultiple(attrs={"class": "city-checkbox"}),
                )
            else:
                return forms.ChoiceField(
                    label=label,
                    required=required,
                    choices=[("", _english_action_text("Selecione..."))] + choices,
                    help_text=help_text,
                    widget=forms.Select(attrs={**base_attrs}),
                )

        if ftype == FIELD_BUILDING_SELECT:
            buildings = self._get_city_buildings()
            choices = [("", _english_action_text("Selecione..."))]
            for item in buildings:
                info = BUILDING_CATALOG.get(item["building"]) or {}
                label = info.get("name") or item["building"]
                choices.append((
                    str(item["position"]),
                    f"{label} (lvl {item['level']}) · pos {item['position']}",
                ))
            return forms.ChoiceField(
                label=label,
                required=required,
                choices=choices,
                help_text=help_text,
                widget=forms.Select(attrs={**base_attrs}),
            )

        if ftype == FIELD_RESOURCE_TYPE:
            choices = [(str(idx), _english_action_text(name)) for idx, name, _ in RESOURCE_CHOICES]
            return forms.ChoiceField(
                label=label,
                required=required,
                choices=choices,
                help_text=help_text,
                widget=forms.RadioSelect(attrs={"class": "resource-radio"}),
            )

        if ftype == FIELD_DONATION_TYPE:
            choices = [(key, _english_action_text(name)) for key, name, _ in DONATION_CHOICES]
            return forms.MultipleChoiceField(
                label=label,
                required=required,
                choices=choices,
                help_text=help_text,
                widget=forms.CheckboxSelectMultiple(attrs={"class": "donation-checkbox"}),
            )

        if ftype == FIELD_CHOICE:
            choices = [(c[0], c[1]) for c in field_def.get("choices", [])]
            if field_def.get("key") == "building_type" and not choices:
                choices = [
                    (building_id, info.get("name", building_id))
                    for building_id, info in sorted(
                        BUILDING_CATALOG.items(),
                        key=lambda entry: entry[1].get("name", entry[0]),
                    )
                ]
            if field_def.get("key") == "post_production_mode":
                return forms.ChoiceField(
                    label=label,
                    required=required,
                    choices=choices,
                    help_text=help_text,
                    widget=forms.RadioSelect(attrs={"class": "choice-radio"}),
                    initial=field_def.get("default", "preserve"),
                )
            widget = forms.Select(attrs={**base_attrs})
            field_choices = [("", _english_action_text("Selecione..."))] + choices
            if field_def.get("key") in {
                "donation_method",
                "transport_load_percent",
                "research_reduction",
                "build_time_reduction",
                "strategy",
                "queue_strategy",
                "post_production_mode",
            }:
                widget = forms.RadioSelect(attrs={"class": "choice-radio"})
                field_choices = choices
            return forms.ChoiceField(
                label=label,
                required=required,
                choices=field_choices,
                help_text=help_text,
                widget=widget,
                initial=field_def.get("default", ""),
            )

        # Fallback: text input
        return forms.CharField(
            label=label,
            required=required,
            help_text=help_text,
            widget=forms.TextInput(attrs=base_attrs),
        )

    def get_inputs_json(self) -> dict:
        """Extract the action inputs from cleaned_data (excluding meta fields)."""
        meta_keys = {"game_account", "action_code"}
        inputs = {}
        for key, value in self.cleaned_data.items():
            if key in meta_keys:
                continue
            # Convert MultipleChoiceField lists to proper format
            if isinstance(value, list):
                inputs[key] = value
            elif value is not None and value != "":
                inputs[key] = value
        return inputs
