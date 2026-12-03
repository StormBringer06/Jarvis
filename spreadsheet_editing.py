"""Reviewed example-table additions that preserve existing OOXML part contents.

This deliberately narrow editor adds one worksheet and one native Excel table.
It does not load/save the existing workbook through a lossy document converter.
"""
from file_arguments import RelativePath
from hashlib import sha256
from io import BytesIO
import re
from xml.sax.saxutils import quoteattr, escape
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from defusedxml import ElementTree as XML
from langchain_core.tools import tool

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
MAX_BYTES = 2 * 1024 * 1024
HEADERS = ("Item", "Quantity", "Unit price (GBP)", "Status")
ROWS = (("Notebook", 3, 4.50, "Ordered"), ("Pens", 12, 1.20, "Received"),
        ("Folders", 5, 2.75, "Pending"), ("Stapler", 2, 8.50, "Ordered"),
        ("Labels", 4, 3.25, "Received"))


def package(raw):
    if len(raw) > MAX_BYTES:
        raise ValueError("Workbook exceeds the 2 MiB editing limit")
    with ZipFile(BytesIO(raw)) as archive:
        entries = archive.infolist()
        if (len(entries) > 2000 or len({item.filename for item in entries}) != len(entries)
                or sum(item.file_size for item in entries) > 32 * 1024 * 1024):
            raise ValueError("Workbook package exceeds editing limits or has duplicate parts")
        for item in entries:
            name = item.filename.casefold()
            if (item.flag_bits & 1 or item.file_size > 8 * 1024 * 1024
                    or (item.file_size > 1024 * 1024 and item.file_size / max(1, item.compress_size) > 1000)
                    or "vbaproject" in name or name.startswith("_xmlsignatures/")):
                raise ValueError("Encrypted, signed, macro-enabled or oversized package parts are unsupported")
        parts = {item.filename: archive.read(item) for item in entries}
    for name in ("xl/workbook.xml", "xl/_rels/workbook.xml.rels", "[Content_Types].xml"):
        if name not in parts:
            raise ValueError("Only standard XLSX workbook packages are supported")
        XML.fromstring(parts[name])
    return parts


def append_xml(raw, local_name, fragment):
    # Preserve namespace declarations, compatibility attributes and all original
    # XML bytes; reserialising can discard prefixes used by mc:Ignorable.
    text = raw.decode("utf-8")
    closing = list(re.finditer(rf"</(?:[A-Za-z_][\w.-]*:)?{local_name}\s*>", text))
    if len(closing) != 1:
        raise ValueError(f"Unsupported {local_name} XML layout")
    match = closing[0]
    result = (text[:match.start()] + fragment + text[match.start():]).encode("utf-8")
    XML.fromstring(result)
    return result


def build_example_table(before):
    parts = package(before)
    workbook = XML.fromstring(parts["xl/workbook.xml"])
    if workbook.tag != f"{{{NS}}}workbook":
        raise ValueError("Only transitional OOXML workbooks are supported")
    protection = workbook.find(f"{{{NS}}}workbookProtection")
    if protection is not None and protection.get("lockStructure", "0").casefold() in {"true", "1"}:
        raise ValueError("Workbook structure is protected")
    sheets = workbook.find(f"{{{NS}}}sheets")
    if sheets is None or not len(sheets):
        raise ValueError("Workbook must contain at least one worksheet")
    if len(sheets) >= 50:
        raise ValueError("Workbook has reached the 50-sheet editing limit")
    names = {sheet.get("name", "").casefold() for sheet in sheets}
    sheet_name, suffix = "Example data", 2
    while sheet_name.casefold() in names:
        sheet_name = f"Example data ({suffix})"
        suffix += 1
    relationships = XML.fromstring(parts["xl/_rels/workbook.xml.rels"])
    relation_ids = {item.get("Id") for item in relationships}
    content_types = XML.fromstring(parts["[Content_Types].xml"])
    if not any(item.get("PartName") == "/xl/workbook.xml" and item.get("ContentType") ==
               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml" for item in content_types):
        raise ValueError("Only non-macro XLSX workbooks are supported")
    table_names = {item.get("name", "").casefold() for item in workbook.iter(f"{{{NS}}}definedName")}
    table_ids = []
    for item in content_types:
        if item.get("ContentType") == "application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml":
            table = XML.fromstring(parts[item.get("PartName").lstrip("/")])
            table_names.add(table.get("displayName", "").casefold())
            table_names.add(table.get("name", "").casefold())
            table_ids.append(int(table.get("id")))
    index = 1
    while (f"xl/worksheets/jarvis{index}.xml" in parts or f"xl/tables/jarvis{index}.xml" in parts
           or f"xl/worksheets/_rels/jarvis{index}.xml.rels" in parts
           or f"JarvisExample{index}".casefold() in table_names or f"jarvisExample{index}" in relation_ids):
        index += 1
    sheet_part = f"xl/worksheets/jarvis{index}.xml"
    table_part = f"xl/tables/jarvis{index}.xml"
    sheet_rels = f"xl/worksheets/_rels/jarvis{index}.xml.rels"
    table_name = f"JarvisExample{index}"
    relationship_id = f"jarvisExample{index}"
    sheet_id = max(int(sheet.get("sheetId")) for sheet in sheets) + 1
    table_id = max(table_ids, default=0) + 1
    if max(sheet_id, table_id) >= 2**32:
        raise ValueError("Workbook identifiers exceed editing limits")
    changed = dict(parts)
    changed["xl/workbook.xml"] = append_xml(parts["xl/workbook.xml"], "sheets",
        f'<sheet xmlns="{NS}" xmlns:r="{DOC}" name={quoteattr(sheet_name)} sheetId="{sheet_id}" r:id="{relationship_id}"/>')
    changed["xl/_rels/workbook.xml.rels"] = append_xml(parts["xl/_rels/workbook.xml.rels"], "Relationships",
        f'<Relationship xmlns="{REL}" Id="{relationship_id}" Type="{DOC}/worksheet" Target="worksheets/jarvis{index}.xml"/>')
    changed["[Content_Types].xml"] = append_xml(parts["[Content_Types].xml"], "Types",
        f'<Override xmlns="{CT}" PartName="/{sheet_part}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        f'<Override xmlns="{CT}" PartName="/{table_part}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml"/>')
    data = (HEADERS, *ROWS)
    rows = []
    for row_index, values in enumerate(data, 1):
        cells = []
        for column, value in zip("ABCD", values):
            address = f"{column}{row_index}"
            cells.append(f'<c r="{address}" t="inlineStr"><is><t>{escape(value)}</t></is></c>' if isinstance(value, str)
                         else f'<c r="{address}" t="n"><v>{value}</v></c>')
        rows.append(f'<row r="{row_index}">' + "".join(cells) + '</row>')
    changed[sheet_part] = (f'<worksheet xmlns="{NS}" xmlns:r="{DOC}"><dimension ref="A1:D6"/>'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
        '<sheetFormatPr defaultRowHeight="15"/><cols><col min="1" max="1" width="24" customWidth="1"/>'
        '<col min="2" max="3" width="20" customWidth="1"/><col min="4" max="4" width="18" customWidth="1"/></cols>'
        '<sheetData>' + "".join(rows) + '</sheetData><tableParts count="1"><tablePart r:id="rId1"/></tableParts></worksheet>').encode()
    changed[sheet_rels] = (f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Type="{DOC}/table" Target="../tables/jarvis{index}.xml"/></Relationships>').encode()
    columns = "".join(f'<tableColumn id="{i}" name={quoteattr(name)}/>' for i, name in enumerate(HEADERS, 1))
    changed[table_part] = (f'<table xmlns="{NS}" id="{table_id}" name="{table_name}" displayName="{table_name}" ref="A1:D6" totalsRowShown="0">'
        '<autoFilter ref="A1:D6"/><tableColumns count="4">' + columns + '</tableColumns>'
        '<tableStyleInfo name="TableStyleMedium2" showFirstColumn="0" showLastColumn="0" showRowStripes="1" showColumnStripes="0"/></table>').encode()
    target = BytesIO()
    with ZipFile(BytesIO(before)) as original, ZipFile(target, "w", compression=ZIP_DEFLATED) as output:
        output.comment = original.comment
        for item in original.infolist():
            output.writestr(item, changed.pop(item.filename))
        for name in sorted(changed):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            output.writestr(info, changed[name])
    after = target.getvalue()
    package(after)
    return after, dict(sheet=sheet_name, table=table_name, range="A1:D6", rows=data)


def review_change(before, after):
    try:
        expected, plan = build_example_table(before)
    except ValueError:
        expected, plan = None, None
    reverse = False
    if expected != after:
        expected, plan = build_example_table(after)
        reverse = True
        if expected != before:
            raise ValueError("Workbook change is not an exact supported table addition or rollback")
    lines = [f"{'REMOVE' if reverse else 'ADD'} worksheet: {plan['sheet']}",
             f"Native Excel table: {plan['table']} | Range: {plan['range']}",
             "Synthetic example data; no real financial or inventory records."]
    for row_index, values in enumerate(plan["rows"], 1):
        for column, value in zip("ABCD", values):
            lines.append(f"{plan['sheet']}!{column}{row_index}: " + (f"{value!r} -> removed with worksheet" if reverse else f"new cell -> {value!r}"))
    lines.append("Existing worksheets, cells, formulas, styles and other package-part contents remain unchanged.")
    return "\n".join(lines) + "\n"


def create_spreadsheet_edit_tools(project_id, session_id=None):
    @tool(response_format="content_and_artifact")
    def propose_example_table(relative_path: RelativePath) -> tuple:
        """ONLY propose five fixed sample stationery rows on a NEW XLSX worksheet.

        Does not save the file. Separate host approval of the full plan is required.
        Cannot create custom tables, customer datasets, specified row counts or user-supplied values.
        Existing worksheets are preserved. Only the fixed synthetic sample is supported.
        """
        try:
            from editing import _project, _snapshot, _store
            if not relative_path.casefold().endswith(".xlsx"):
                raise ValueError("Example tables require an existing .xlsx workbook")
            _, before, metadata = _snapshot(_project(project_id), relative_path)
            after, plan = build_example_table(before)
            proposal_id = _store(project_id, session_id, relative_path, before, after, metadata)
            return f"Workbook proposal {proposal_id} prepared. No workbook changed.", dict(
                ok=True, kind="edit_proposal", proposal_id=proposal_id, workbook_plan=plan,
                source_sha256=sha256(before).hexdigest())
        except Exception as exc:
            return f"Workbook proposal failed: {type(exc).__name__}: {exc}", {"ok": False}
    return [propose_example_table]
