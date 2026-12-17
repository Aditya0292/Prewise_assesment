from app.qualification.schema import BUSINESS_FIELDS, Qualification


def unknown_facts() -> Qualification:
    return Qualification.model_validate(
        {
            **dict.fromkeys(BUSINESS_FIELDS),
            "language": "und",
            "risk_flags": [],
            "missing_fields": list(BUSINESS_FIELDS),
            "conflicts": [],
        }
    )


def merge_facts(
    previous: Qualification, current: Qualification, retracted: tuple[str, ...] = ()
) -> Qualification:
    fields = {field: getattr(previous, field) for field in BUSINESS_FIELDS}
    conflicts = {conflict.field: conflict for conflict in previous.conflicts}
    current_conflicts = {conflict.field: conflict for conflict in current.conflicts}
    for field in BUSINESS_FIELDS:
        value = getattr(current, field)
        if field in current_conflicts:
            fields[field] = None
            conflicts[field] = current_conflicts[field]
        elif field in retracted:
            fields[field] = None
            conflicts.pop(field, None)
        elif value is not None:
            fields[field] = value
            conflicts.pop(field, None)
    return Qualification.model_validate(
        {
            **fields,
            "language": current.language
            if current.language != "und"
            else previous.language,
            "risk_flags": current.risk_flags,
            "missing_fields": [
                field for field in BUSINESS_FIELDS if fields[field] is None
            ],
            "conflicts": list(conflicts.values()),
        }
    )
