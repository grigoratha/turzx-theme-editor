"""Bind editable Common Text objects to genuine native userDefine text slots.

The stock 3.5-inch .data format cannot serialize an unbounded 'custom' widget.
Landscape has four native userDefine slots; portrait has one. Preserve all
editable text settings when upgrading legacy JSON rather than silently
skipping a widget during export.
"""
from __future__ import annotations

from functools import lru_cache
from theme_engine import design_template


@lru_cache(maxsize=2)
def native_user_text_slots(orientation: str) -> tuple[str, ...]:
    slots = design_template(orientation)['available_slots']
    return tuple(sorted(
        (key.split(':', 1)[1] for key in slots
         if key.startswith('text:userDefine') and '__native' not in key),
        key=lambda name: (int(name[len('userDefine'):])
                          if name[len('userDefine'):].isdigit() else 9999, name),
    ))


def first_free_user_text_slot(orientation: str, widgets: list[dict]) -> str | None:
    """Return the next true native slot, reserving room for legacy texts."""
    used = {w['name'] for w in widgets if w.get('kind') == 'text'}
    remaining = [name for name in native_user_text_slots(orientation)
                 if name not in used]
    pending = sum(w.get('kind') == 'custom' for w in widgets)
    return remaining[pending] if pending < len(remaining) else None


def upgrade_common_texts(design: dict, *, strict: bool = True) -> dict:
    """Return upgraded project, without mutating its JSON source.

    Legacy CommonText_N objects are allocated free native text slots in their
    original order. If the screen has too few slots, refuse native export
    instead of losing content; with strict=False retain the original project
    so that the editor can still open and let the user remove extra texts.
    """
    widgets = design.get('widgets', [])
    legacy = [w for w in widgets if w.get('kind') == 'custom']
    if not legacy:
        return design
    used = {w['name'] for w in widgets if w.get('kind') == 'text'}
    slots = native_user_text_slots(design['orientation'])
    free = [name for name in slots if name not in used]
    if len(legacy) > len(free):
        if not strict:
            return design
        raise ValueError(
            f'This {design["orientation"]} theme has {len(free)} free native '
            f'user-defined text slot(s), but contains {len(legacy)} Common Text '
            'component(s). Remove the extra text components before saving .data.'
        )
    allocation = iter(free)
    converted = []
    for widget in widgets:
        if widget.get('kind') != 'custom':
            converted.append(widget)
            continue
        upgraded = {k: v for k, v in widget.items()
                    if k not in ('width', 'height', 'z_index')}
        upgraded['kind'] = 'text'
        upgraded['name'] = next(allocation)
        # Stock userDefine fields are long strings; do not use the different
        # GDI short-string preview path for a newly allocated native field.
        upgraded['native_is_long_string'] = True
        converted.append(upgraded)
    return {**design, 'widgets': converted}
