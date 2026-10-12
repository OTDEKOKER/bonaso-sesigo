"""Excel export for a generated funder-report figure.

Exports exactly what the preview shows — the same filtered, permission-scoped
data the generator returned — plus the applied filters, narrative, warnings and
who/when metadata, so an M&E officer's export is reproducible and never contains
data outside the caller's scope (the caller already scoped the payload).
"""
from __future__ import annotations

from datetime import datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

_COMPLIANCE_LABELS = {
    'submitted': 'Submitted', 'late': 'Late', 'not_submitted': 'Not submitted',
    'not_opened': 'Not opened', 'na': 'N/A',
}

# Chart types that render as a clustered/stacked/horizontal bar.
_CHART_BAR_TYPES = {
    'grouped_bar', 'stacked_bar', 'horizontal_bar', 'achieved_vs_target', 'cascade',
}


def _figure_sheet_name(number: str, title: str, idx: int, used: set) -> str:
    """A unique, Excel-legal (<=31 char, no []:*?/\\) sheet name for a figure."""
    base = (number or f'Fig {idx}').strip() or f'Fig {idx}'
    for ch in '[]:*?/\\':
        base = base.replace(ch, ' ')
    base = base[:28].strip() or f'Fig {idx}'
    name, k = base, 1
    while name in used:
        k += 1
        name = f'{base[:26]} {k}'
    used.add(name)
    return name


def _embed_chart(ws, fig: dict, *, header_row: int, first_row: int, last_row: int, n_value_cols: int):
    """Embed a native chart over an already-written table. The table is assumed to
    have category labels in column 1 and ``n_value_cols`` numeric series in columns
    2..(1+n) with series names on ``header_row`` and data on ``first_row..last_row``.
    Charts are anchored to the right of the table so they never cover the numbers."""
    if last_row < first_row or n_value_cols < 1:
        return
    ctype = fig.get('chart_type')
    if ctype in _CHART_BAR_TYPES:
        chart = BarChart()
        chart.type = 'bar' if ctype == 'horizontal_bar' else 'col'
        chart.grouping = 'stacked' if ctype == 'stacked_bar' else 'clustered'
        if ctype == 'stacked_bar':
            chart.overlap = 100
    elif ctype == 'pie':
        chart = PieChart()
    elif ctype == 'line':
        chart = LineChart()
    else:
        chart = BarChart()
        chart.type = 'col'
        chart.grouping = 'clustered'
    chart.title = f"{fig.get('figure_number', '')} {fig.get('title', '')}".strip()
    chart.height, chart.width = 9, 20
    data = Reference(ws, min_col=2, max_col=1 + n_value_cols, min_row=header_row, max_row=last_row)
    cats = Reference(ws, min_col=1, min_row=first_row, max_row=last_row)
    chart.add_data(data, titles_from_data=True)
    chart.set_categories(cats)
    if isinstance(chart, (BarChart, LineChart)):
        chart.y_axis.title = 'No. of People'
    ws.add_chart(chart, f'{get_column_letter(n_value_cols + 4)}2')


def _write_figure_table_and_chart(ws, fig: dict):
    """Write one figure's title + data table (or compliance matrix) onto ``ws`` and,
    for chartable figures, embed a native chart. Shared by the whole-report export
    and the single-figure export so both render identical tables + graphs."""
    ws.cell(row=1, column=1,
            value=f"{fig.get('figure_number', '')} {fig.get('title', '')}".strip()).font = Font(bold=True, size=12)
    bold = Font(bold=True)

    compliance = fig.get('compliance')
    if compliance and compliance.get('rows'):
        quarters = compliance['quarters']
        for c, h in enumerate(['Coordinator / CSO'] + quarters, start=1):
            ws.cell(row=3, column=c, value=h).font = bold
        for i, row in enumerate(compliance['rows']):
            r = 4 + i
            ws.cell(row=r, column=1, value=row['coordinator'])
            for j, cell in enumerate(row['cells']):
                ws.cell(row=r, column=2 + j, value=_COMPLIANCE_LABELS.get(cell['status'], cell['status']))
        ws.column_dimensions['A'].width = 32
        return

    categories = fig.get('categories', [])
    series = fig.get('series', [])
    if not categories or not series:
        ws.cell(row=3, column=1, value=f"Total: {fig.get('totals', {}).get('total')}")
        return

    target = fig.get('target')
    header = ['Category'] + [s['name'] for s in series] + (['Target'] if target else [])
    if fig.get('achievement_percent'):
        header.append('Achievement %')
    for c, h in enumerate(header, start=1):
        ws.cell(row=3, column=c, value=h).font = bold
    for i, cat in enumerate(categories):
        r = 4 + i
        ws.cell(row=r, column=1, value=cat)
        col = 2
        for s in series:
            ws.cell(row=r, column=col, value=s['data'][i] if i < len(s['data']) else None)
            col += 1
        if target:
            ws.cell(row=r, column=col, value=target[i] if i < len(target) else None)
            col += 1
        if fig.get('achievement_percent'):
            ap = fig['achievement_percent']
            ws.cell(row=r, column=col, value=ap[i] if i < len(ap) else None)
    ws.column_dimensions['A'].width = 36

    last_row = 3 + len(categories)
    if fig.get('narrative'):
        ws.cell(row=last_row + 2, column=1, value=fig['narrative'])
    # Chart over the series (+ target), excluding the Achievement % column.
    n_value_cols = len(series) + (1 if target else 0)
    _embed_chart(ws, fig, header_row=3, first_row=4, last_row=last_row, n_value_cols=n_value_cols)


def _write_context_sheet(wb, payload, user):
    """Context sheet: filters, scope, narrative, warnings, metadata."""
    bold = Font(bold=True)
    totals = payload.get('totals', {})
    ctx = wb.create_sheet('Context')
    lines = [
        ('Figure', f"{payload.get('figure_number', '')} {payload.get('title', '')}".strip()),
        ('Chart type', payload.get('chart_type', '')),
        ('Period', payload.get('period_label') or f"{payload.get('period_start')} – {payload.get('period_end')}"),
        ('Grouping', payload.get('grouping_dimension', '')),
        ('Secondary grouping', payload.get('secondary_grouping_dimension', '')),
        ('Total', totals.get('total')),
        ('Target', totals.get('target')),
        ('Achievement %', totals.get('achievement_percent')),
        ('Approved data only', 'Yes' if payload.get('scope', {}).get('approved_only', True) else 'No'),
        ('Scope', 'All permitted' if payload.get('scope', {}).get('unrestricted') else
                  f"orgs: {payload.get('scope', {}).get('organization_ids')}"),
        ('Generated by', getattr(user, 'username', '')),
        ('Generated at', datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')),
    ]
    for r, (k, v) in enumerate(lines, start=1):
        ctx.cell(row=r, column=1, value=k).font = bold
        ctx.cell(row=r, column=2, value=str(v) if v is not None else '')

    r = len(lines) + 2
    ctx.cell(row=r, column=1, value='Applied filters').font = bold
    for k, v in (payload.get('applied_filters') or {}).items():
        r += 1
        ctx.cell(row=r, column=1, value=k)
        ctx.cell(row=r, column=2, value=str(v))

    r += 2
    ctx.cell(row=r, column=1, value='Narrative').font = bold
    ctx.cell(row=r + 1, column=1, value=payload.get('narrative', ''))

    r += 3
    ctx.cell(row=r, column=1, value='Warnings').font = bold
    for w in payload.get('warnings', []):
        r += 1
        ctx.cell(row=r, column=1, value=f'• {w}')


def figure_to_xlsx(payload: dict, *, figure, user) -> bytes:
    wb = Workbook()

    # ── Data sheet: categories × series (+ target / achievement %) ────────────
    ws = wb.active
    ws.title = 'Data'
    bold = Font(bold=True)
    ws['A1'] = f"{payload.get('figure_number', '')} {payload.get('title', figure.title)}".strip()
    ws['A1'].font = Font(bold=True, size=13)

    # Reporting-compliance matrix: coordinator × quarter status labels.
    compliance = payload.get('compliance')
    if compliance and compliance.get('rows'):
        quarters = compliance['quarters']
        for c, h in enumerate(['Coordinator / CSO'] + quarters, start=1):
            ws.cell(row=3, column=c, value=h).font = bold
        for i, row in enumerate(compliance['rows']):
            r = 4 + i
            ws.cell(row=r, column=1, value=row['coordinator'])
            for j, cell in enumerate(row['cells']):
                ws.cell(row=r, column=2 + j, value=_COMPLIANCE_LABELS.get(cell['status'], cell['status']))
        _write_context_sheet(wb, payload, user)
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()

    header = ['Category'] + [s['name'] for s in payload.get('series', [])]
    if payload.get('target'):
        header.append('Target')
    if payload.get('achievement_percent'):
        header.append('Achievement %')
    row0 = 3
    for c, h in enumerate(header, start=1):
        cell = ws.cell(row=row0, column=c, value=h)
        cell.font = bold

    categories = payload.get('categories', [])
    series = payload.get('series', [])
    for i, cat in enumerate(categories):
        r = row0 + 1 + i
        ws.cell(row=r, column=1, value=cat)
        col = 2
        for s in series:
            ws.cell(row=r, column=col, value=s['data'][i] if i < len(s['data']) else None)
            col += 1
        if payload.get('target'):
            ws.cell(row=r, column=col, value=payload['target'][i] if i < len(payload['target']) else None)
            col += 1
        if payload.get('achievement_percent'):
            ap = payload['achievement_percent']
            ws.cell(row=r, column=col, value=ap[i] if i < len(ap) else None)

    totals = payload.get('totals', {})
    tr = row0 + 1 + len(categories) + 1
    ws.cell(row=tr, column=1, value='TOTAL').font = bold
    ws.cell(row=tr, column=2, value=totals.get('total'))

    # Native chart over the series (+ target), excluding the Achievement % column.
    if categories and series:
        n_value_cols = len(series) + (1 if payload.get('target') else 0)
        _embed_chart(ws, payload, header_row=row0, first_row=row0 + 1,
                     last_row=row0 + len(categories), n_value_cols=n_value_cols)

    _write_context_sheet(wb, payload, user)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def report_to_docx(*, template_name: str, period_label: str, sections: list, user) -> bytes:
    """Render a whole generated report to a Word document: title page, then each
    section with its figures (data table + narrative + warnings). Consumes the
    same normalized, already-scoped figure payloads the dashboard renders."""
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading(template_name, level=0)
    doc.add_paragraph(f'Reporting period: {period_label}')
    doc.add_paragraph(
        f'Generated by {getattr(user, "username", "")} on '
        f'{datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}'
    )
    doc.add_paragraph(
        'Figures are generated from approved aggregate data within the '
        'generating user\'s permission scope.'
    ).runs[0].italic = True

    for section in sections:
        title = section.get('title', '')
        obj = section.get('objective_label')
        doc.add_heading(f'{obj + ": " if obj else ""}{title}', level=1)
        figures = section.get('figures', [])
        if not figures:
            doc.add_paragraph('No active figures in this section.')
            continue
        for fig in figures:
            heading = f"{fig.get('figure_number', '')} {fig.get('title', '')}".strip()
            doc.add_heading(heading, level=2)

            totals = fig.get('totals', {})
            meta = [f"Total: {totals.get('total')}"]
            if totals.get('target') is not None:
                meta.append(f"Target: {totals.get('target')}")
            if totals.get('achievement_percent') is not None:
                meta.append(f"Achievement: {totals.get('achievement_percent')}%")
            doc.add_paragraph(' · '.join(str(m) for m in meta))

            compliance = fig.get('compliance')
            if compliance and compliance.get('rows'):
                quarters = compliance['quarters']
                table = doc.add_table(rows=1, cols=1 + len(quarters))
                table.style = 'Light Grid Accent 1'
                hdr = table.rows[0].cells
                hdr[0].text = 'Coordinator / CSO'
                for i, q in enumerate(quarters):
                    hdr[1 + i].text = q
                for row in compliance['rows']:
                    cells = table.add_row().cells
                    cells[0].text = str(row['coordinator'])
                    for i, c in enumerate(row['cells']):
                        cells[1 + i].text = _COMPLIANCE_LABELS.get(c['status'], c['status'])

            categories = fig.get('categories', [])
            series = fig.get('series', [])
            if categories and series:
                cols = 1 + len(series) + (1 if fig.get('target') else 0)
                table = doc.add_table(rows=1, cols=cols)
                table.style = 'Light Grid Accent 1'
                hdr = table.rows[0].cells
                hdr[0].text = 'Category'
                for i, s in enumerate(series):
                    hdr[1 + i].text = s['name']
                if fig.get('target'):
                    hdr[-1].text = 'Target'
                for r, cat in enumerate(categories):
                    cells = table.add_row().cells
                    cells[0].text = str(cat)
                    for i, s in enumerate(series):
                        cells[1 + i].text = str(s['data'][r] if r < len(s['data']) else '')
                    if fig.get('target'):
                        tgt = fig['target']
                        cells[-1].text = str(tgt[r] if r < len(tgt) else '')

            if fig.get('narrative'):
                doc.add_paragraph(fig['narrative'])
            for w in fig.get('warnings', []):
                p = doc.add_paragraph(f'⚠ {w}')
                p.runs[0].font.size = Pt(9)

    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def report_to_xlsx(*, template_name: str, period_label: str, sections: list, user) -> bytes:
    """Render a WHOLE generated report to an .xlsx workbook: a Summary sheet (title +
    one line per figure with its totals) then ONE sheet per active figure \u2014 each a
    data table with a native embedded chart for chartable figures (bar / pie / line);
    compliance/matrix figures render as a table. Consumes the same normalized figure
    payloads as report_to_docx."""
    wb = Workbook()
    summ = wb.active
    summ.title = 'Summary'

    summ.cell(row=1, column=1, value=template_name).font = Font(bold=True, size=14)
    summ.cell(row=2, column=1, value=f'Reporting period: {period_label}')
    summ.cell(row=3, column=1,
              value=(f'Generated by {getattr(user, "username", "")} on '
                     f'{datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")}'))
    summ.cell(row=4, column=1,
              value=("Figures are generated from approved aggregate data within the "
                     "generating user's permission scope."))
    summ.column_dimensions['A'].width = 80

    r = 6
    used: set = set()
    idx = 0
    for section in sections:
        obj = section.get('objective_label')
        summ.cell(row=r, column=1,
                  value=f"{obj + ': ' if obj else ''}{section.get('title', '')}").font = Font(bold=True, size=12)
        r += 1
        figures = section.get('figures', [])
        if not figures:
            summ.cell(row=r, column=1, value='No active figures in this section.')
            r += 2
            continue
        for fig in figures:
            idx += 1
            label = f"{fig.get('figure_number', '')} {fig.get('title', '')}".strip()
            totals = fig.get('totals', {})
            meta = [f"Total: {totals.get('total')}"]
            if totals.get('target') is not None:
                meta.append(f"Target: {totals.get('target')}")
            if totals.get('achievement_percent') is not None:
                meta.append(f"Achievement: {totals.get('achievement_percent')}%")
            meta_str = ' \u00b7 '.join(str(m) for m in meta)
            summ.cell(row=r, column=1, value=label + '  \u2014  ' + meta_str)
            r += 1
            name = _figure_sheet_name(fig.get('figure_number', ''), fig.get('title', ''), idx, used)
            _write_figure_table_and_chart(wb.create_sheet(name), fig)
        r += 1

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
