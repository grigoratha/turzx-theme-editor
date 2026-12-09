"""Native Turing 3.5-inch slot associations for the Studio toolbox.

The stock application's text, StatusBar and ArchStatusBar collections contain
independent instances of a metric.  Display names are intentionally separate
from the serialized native item names (including original spelling quirks).

Only advertise combinations shown in the original application; the presence of
an extra dormant field in a specific scaffold is not sufficient to advertise a
new widget type.
"""

# Exact native slot names.  The *keys* are the existing Studio toolbox names.
# The order within each entry controls only type availability, not first-add
# default (which remains Bar > Text > Arc when possible).
METRIC_SLOTS = {
    'CpuTemp': {'text': 'CpuTemp', 'bar': 'CpuTemp'},
    'CpuLoad': {'text': 'CpuLoad', 'bar': 'CpuLoad', 'arc': 'CpuLoad'},
    'CpuFan': {'text': 'CpuFan'},
    'CpuPower': {'text': 'CpuPower'},
    'CpuFreq': {'text': 'CpuFreq', 'bar': 'CpuFreq'},
    'GpuRam': {'text': 'GpuRam', 'bar': 'GpuRamLoad'},
    'GpuLoad': {'text': 'GpuLoad', 'bar': 'GpuLoad', 'arc': 'GpuLoad'},
    'GpuFan': {'text': 'GpuFan'},
    'GpuTemp': {'text': 'GpuTemp', 'bar': 'GpuTemp'},
    'RamValue': {'text': 'RamValue'},
    'RamLoad': {'text': 'RamLoad', 'bar': 'RamLoad', 'arc': 'RamLoad'},
    'HDDTemp': {'text': 'HDDTemp'},
    'HDDLoad': {'text': 'HDDLoad', 'bar': 'HDDLoad', 'arc': 'HDDLoad'},
    'InternetUp': {'text': 'InternetUp'},
    'InternetDown': {'text': 'InternetDown'},
    'Date': {'text': 'Date'},
    'Time': {'text': 'Time'},
    'Weather': {'text': 'Weather'},
    # The stock NRBF field is literally 'VulomeLoad', despite the original
    # editor displaying VolumeLoad.  Do not rename serialized native fields.
    'Volume': {'text': 'VulomeLoad', 'bar': 'Volume', 'arc': 'Volume'},
}

PREFERRED_ADD_ORDER = ('bar', 'text', 'arc')
PROPERTY_TYPE_ORDER = ('text', 'bar', 'arc')

_NATIVE_TO_METRIC = {
    (kind, native_name): metric
    for metric, choices in METRIC_SLOTS.items()
    for kind, native_name in choices.items()
}
# Accept the correctly spelled form too if it occurs in a different native
# build; the two names are never renamed during import/export.
_NATIVE_TO_METRIC[('text', 'VolumeLoad')] = 'Volume'


def metric_for_native_slot(kind: str, native_name: str) -> str:
    """Return the friendly toolbox identity without changing serialized names."""
    return _NATIVE_TO_METRIC.get((kind, native_name), native_name)


def native_choices(metric: str, available_slots) -> list[tuple[str, str]]:
    """Native forms supported by both the official menu and this scaffold."""
    slots = set(available_slots)
    mapping = METRIC_SLOTS.get(metric)
    if mapping is None:
        # Other native text fields, including userDefineN, remain addressable
        # as exactly their own slot (and must never offer invented bar/arc).
        return [(kind, metric) for kind in PROPERTY_TYPE_ORDER
                if f'{kind}:{metric}' in slots]
    results=[]
    for kind in PROPERTY_TYPE_ORDER:
        if kind not in mapping:
            continue
        native_name=mapping[kind]
        if f'{kind}:{native_name}' not in slots:
            if metric == 'Volume' and kind == 'text' and 'text:VolumeLoad' in slots:
                native_name='VolumeLoad'
            else:
                continue
        results.append((kind,native_name))
    return results


def choices_for_widget(widget: dict, available_slots) -> list[tuple[str, str]]:
    return native_choices(metric_for_native_slot(widget['kind'], widget['name']), available_slots)


def first_unused_choice(metric: str, available_slots, used_slots):
    """Pick one native slot per add action; return None only when all are used."""
    choices = native_choices(metric, available_slots)
    used = set(used_slots)
    for kind in PREFERRED_ADD_ORDER:
        for candidate in choices:
            if candidate[0] == kind and f'{candidate[0]}:{candidate[1]}' not in used:
                return candidate
    return None
