"""Stock-like previews for Turing clock widget values.

The native application supplies date and time at runtime. The dynamic values
are only preview samples: they are never written into the .data theme.
"""
from datetime import date, datetime


def stock_date_text(value: date) -> str:
    """Stock date shape observed on 2026-12-03: 2026/12/3."""
    return f'{value.year}/{value.month}/{value.day}'


def stock_time_text(value: datetime) -> str:
    return f'{value.hour:02d}:{value.minute:02d}'


def widget_preview_text(name: str, data: dict, samples: dict, now: datetime | None = None) -> str:
    if 'text' in data:
        return str(data['text'])
    if name not in ('Date','Time'):
        return str(samples.get(name, '42'))
    current = now or datetime.now()
    return stock_date_text(current.date()) if name == 'Date' else stock_time_text(current)
