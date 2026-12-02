"""Calendar periods shared by spreadsheet imports and batch analysis."""
import re
from functools import lru_cache
from datetime import date, datetime

LABELS = ('Янв','Фев','Мар','Апр','Май','Июн','Июл','Авг','Сен','Окт','Ноя','Дек')
ENGLISH = 'jan feb mar apr may jun jul aug sep oct nov dec'.split()


def relative_index(value, indexed=False):
    text = str(value).strip().lower()
    match = re.fullmatch(r'(?:(?:месяц|month)\s*№?\s*)?(\d+)',text)
    if not match:
        raise ValueError('Не распознан период')
    n = int(match[1])
    index = n if indexed or n==0 else n-1
    if not 0<=index<=239:
        raise ValueError('Месяц вне диапазона')
    return index


def is_relative_label(value):
    return bool(re.match(r'^\s*(?:месяц|month)\s*(?:№|\d|$)',str(value or ''),re.I))


@lru_cache(maxsize=1024)
def period(value):
    if isinstance(value,date):
        return value.year,value.month
    text = str(value or '').strip().lower()
    if text.isdecimal() and 1<=int(text)<=12:
        return 0,int(text)
    if 't' in text or ' ' in text:
        try:
            d = datetime.fromisoformat(str(value).strip())
            return d.year,d.month
        except ValueError:
            pass
    for fmt in ('%Y-%m','%m.%Y','%Y-%m-%d','%d.%m.%Y'):
        try:
            d = datetime.strptime(text,fmt)
            return d.year,d.month
        except ValueError:
            pass
    for n,(ru,en) in enumerate(zip(LABELS,ENGLISH),1):
        stem = ru.lower() if n!=5 else 'ма[йяе]'
        if re.search(r'\b(?:'+stem+'|'+en+r')[а-яa-z]*\b',text):
            year = re.search(r'\b(?:19|20)\d{2}\b',text)
            return int(year[0]) if year else 0,n
    return None


def resolve_periods(values):
    """For undated month names, place the year boundary in the largest gap."""
    values = set(values)
    if not values:
        return {}
    numbers = sorted({n for _,n in values})
    start = max(numbers,key=lambda n:(n-numbers[numbers.index(n)-1])%12)
    # Years 0 and 1 mark inferred ordering in a yearless September–February book.
    known = sorted((y,n) for y,n in values if y>1)
    base = known[0][0] - int(known[0][1]<start) if known else 0
    resolved = {}
    for y,n in values:
        matches = [p for p in known if p[1]==n]
        resolved[y,n] = (y,n) if y>1 else (matches[0] if matches else (base+int(n<start),n))
    return resolved


def reporting_period(label, submitted):
    """A January submission may describe December of the preceding year."""
    actual = period(label)
    stamp = period(submitted)
    if actual and not actual[0] and stamp and stamp[0]:
        year,month = stamp
        closest = min(range(year-1,year+2),key=lambda y:abs((y-year)*12+actual[1]-month))
        return closest,actual[1]
    return actual


def labels_for(periods):
    months = [n for _,n in periods]
    show_year = len(months)!=len(set(months)) or any(
        (b[0]-a[0])*12+b[1]-a[1]>=12 for a,b in zip(periods,periods[1:]))
    return [LABELS[n-1]+(f' {y}' if show_year and y>1 else '') for y,n in periods]
