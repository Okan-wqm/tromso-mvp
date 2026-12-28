"""Model fields and form fields the tabs share."""
import json
import re

from django import forms
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.db import models
from django.forms.fields import InvalidJSONInput


class ChoiceArrayField(ArrayField):
    """Several values of one list of choices, e.g. everything a supplier supplies: a PostgreSQL array of
    the base field's choices, shown in a form as a check box per choice. The values are stored once each,
    in the order of the choices, whatever wrote them. The model adds the database checks it needs (the
    values among the choices, at least one), and the activity log shows the labels (core.audit)."""

    def formfield(self, **kwargs):
        # ArrayField's own form field is a comma-separated text box; a list of choices is check boxes.
        defaults = {
            'form_class': forms.TypedMultipleChoiceField, 'choices': self.base_field.choices,
            'coerce': self.base_field.to_python, 'widget': forms.CheckboxSelectMultiple,
        }
        return models.Field.formfield(self, **{**defaults, **kwargs})

    def pre_save(self, model_instance, add):
        values = getattr(model_instance, self.attname)
        if values is not None:
            order = {value: index for index, value in enumerate(choice for choice, _ in self.base_field.flatchoices)}
            values = sorted(dict.fromkeys(values), key=lambda value: order.get(value, len(order)))
            setattr(model_instance, self.attname, values)
        return values


class LinesField(forms.CharField):
    """Text of several lines whose length is counted as the person's browser counts it: a browser sends each line break as
    two characters (CR LF) and counts one, so a message of exactly the longest length was refused as too long (COM-15).
    What is read, counted and stored has one (LF)."""

    def to_python(self, value):
        return super().to_python(value).replace('\r\n', '\n')


def _stored(found):
    """Whether PostgreSQL's jsonb holds a value Python read as JSON: no NUL and no half of a surrogate pair in a text, and
    no NaN or Infinity, all of which Python takes."""
    try:
        text = json.dumps(found, ensure_ascii=False, allow_nan=False)
        text.encode()
    except ValueError:
        return False
    return not re.search(r'(?<!\\)(?:\\\\)*\\u0000', text)


class StoredJSONField(forms.JSONField):
    """JSON typed into a form (a channel's address, a card template's layout): what the database cannot hold is refused as
    no valid JSON, and shown again as it was typed: read and written anew, half a surrogate pair cannot even be sent."""

    def to_python(self, value):
        found = super().to_python(value)
        if not _stored(found):
            raise ValidationError(self.error_messages['invalid'], code='invalid')
        return found

    def bound_data(self, data, initial):
        shown = super().bound_data(data, initial)
        return shown if isinstance(shown, InvalidJSONInput) or _stored(shown) else InvalidJSONInput(data)
