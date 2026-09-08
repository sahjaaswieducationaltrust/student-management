"""Validate employment boundaries against the complete saved employee record."""
from fastapi import HTTPException

from .finance import as_date


def validate_employment(person):
    joined = as_date(person.get('date_of_joining'))
    relieved = as_date(person.get('relieving_date'))
    if person.get('status') == 'inactive' and not relieved:
        raise HTTPException(422, 'Enter the relieving date (last working day) for an inactive employee')
    if joined and relieved and relieved < joined:
        raise HTTPException(422, 'Relieving date cannot be before the joining date')
