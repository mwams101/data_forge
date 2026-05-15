"""
cleaner/templatetags/cleaner_extras.py

Usage in templates:
  {% load cleaner_extras %}
  {{ row|get_item:header }}
  {{ entry.timestamp|replace:"T":" " }}
"""
from django import template

register = template.Library()


@register.filter
def get_item(dictionary, key):
    """Retrieve a value from a dict by key in a template."""
    if isinstance(dictionary, dict):
        return dictionary.get(key, "")
    return ""


@register.filter
def replace(value, arg):
    if not arg:
        return value
    parts = arg.split("|", 1)
    old = parts[0]
    new = parts[1] if len(parts) == 2 else ""
    return str(value).replace(old, new)