from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def tr(context, key: str) -> str:
    translations = context.get("studio_translations") or {}
    return translations.get(key, key)
