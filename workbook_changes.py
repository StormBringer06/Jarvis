"""Bounded, plan-driven XLSX edits. Untouched ZIP parts retain their contents."""
from file_arguments import RelativePath
from io import BytesIO
import math
import posixpath
import re
from typing import Literal
from urllib.parse import unquote
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from defusedxml import minidom
from langchain_core.tools import tool
from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.styles.numbers import BUILTIN_FORMATS, BUILTIN_FORMATS_REVERSE
from openpyxl.utils.cell import get_column_letter, range_boundaries
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, StrictStr

from spreadsheet_editing import package, append_xml, NS, REL, DOC, CT

MAX_CELLS = 200
MAX_FORMULAS = 2000
FORMATS = {"General", "0", "0.00", "#,##0", "#,##0.00", "0%", "0.00%", "£#,##0.00", "yyyy-mm-dd"}
FUNCTIONS = {"SUM", "SUMIF", "SUMIFS", "AVERAGE", "AVERAGEIF", "MIN", "MAX", "COUNT", "COUNTA",
    "COUNTIF", "COUNTIFS", "ROUND", "ROUNDUP", "ROUNDDOWN", "ABS", "IF", "IFERROR", "AND", "OR", "NOT",
    "DATE", "YEAR", "MONTH", "DAY", "CONCAT", "CONCATENATE", "TEXT", "LEN", "LEFT", "RIGHT", "TRIM",
    "UPPER", "LOWER", "VLOOKUP", "INDEX", "MATCH"}
CellValue = StrictInt | StrictFloat | StrictBool | StrictStr | None


class CellFormat(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    cell_range: str
    bold: bool | None = None
    number_format: Literal["General", "0", "0.00", "#,##0", "#,##0.00", "0%", "0.00%", "£#,##0.00", "yyyy-mm-dd"] | None = None


class WorksheetChanges(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sheet_name: str = Field(min_length=1, max_length=31)
    create_sheet: bool = False
    start_cell: str = Field(default="A1",
        description="Top-left destination of the values matrix. Supply the exact requested cell for a value update; omission writes at A1. Formatting ranges and formula addresses do not position values. For one value at D6 use start_cell='D6', values=[[42]].")
    values: list[list[CellValue]] | None = Field(default=None, max_length=50,
        description="Two-dimensional row matrix written at start_cell, e.g. [[42]] for one cell; never [42]. Every row has the same width. Set start_cell explicitly for a requested destination. For ordinary updates include only requested values, without an added header/title row. Headers are required only when as_table=true. Numbers are JSON numbers, not quoted strings. Blank/formula positions use null.")
    formulas: dict[str, str] = Field(default_factory=dict,
        description="Individual A1 address to =formula. Leave these positions null in values.")
    formats: list[CellFormat] = Field(default_factory=list, max_length=20)
    column_widths: dict[str, float | int] = Field(default_factory=dict,
        description="Only explicitly requested column widths, keyed by column letter.")
    as_table: bool = Field(default=False,
        description="Set true when asked to create an Excel table. Requires headers and at least one data row in values.")
    table_name: str | None = Field(default=None, description="Exact requested native Excel table name, with as_table=true.")


def parse(raw):
    return minidom.parseString(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)


def local(node):
    return node.localName or node.nodeName.split(":")[-1]


def children(node, name=None):
    if node is None:
        return []
    return [item for item in node.childNodes if item.nodeType == item.ELEMENT_NODE
            and (name is None or local(item) == name)]


def child(node, name):
    return next(iter(children(node, name)), None)


def text(node):
    if node is None:
        return ""
    return "".join(item.data if item.nodeType in (item.TEXT_NODE, item.CDATA_SECTION_NODE) else text(item)
                   for item in node.childNodes)


def element(doc, name, attrs=None, value=None):
    prefix = doc.documentElement.prefix
    node = doc.createElementNS(doc.documentElement.namespaceURI, f"{prefix}:{name}" if prefix else name)
    for key, item in (attrs or {}).items():
        node.setAttribute(key, str(item))
    if value is not None:
        node.appendChild(doc.createTextNode(str(value)))
    return node


def serialise(doc):
    return doc.toxml(encoding="utf-8")


def ordered(parent, node, order):
    position = order.index(local(node))
    later = next((item for item in children(parent) if local(item) in order and order.index(local(item)) > position), None)
    parent.insertBefore(node, later)


def native_bounds(reference):
    if not re.fullmatch(r"[A-Za-z]{1,3}[1-9]\d{0,6}(?::[A-Za-z]{1,3}[1-9]\d{0,6})?", reference):
        raise ValueError("Use valid A1 addresses/ranges")
    result = range_boundaries(reference.upper())
    left, top, right, bottom = result
    if not 1 <= left <= right <= 16384 or not 1 <= top <= bottom <= 1048576:
        raise ValueError("Cell address is outside supported worksheet bounds")
    return result


def bounds(reference):
    result = native_bounds(reference)
    if result[3] > 10000:
        raise ValueError("Edits are restricted to the first 10000 rows")
    return result


def addresses(reference):
    left, top, right, bottom = bounds(reference)
    if (right-left+1)*(bottom-top+1) > MAX_CELLS or right-left+1 > 20 or bottom-top+1 > 50:
        raise ValueError("An edit range is limited to 200 cells, 50 rows and 20 columns")
    return [f"{get_column_letter(column)}{row}" for row in range(top, bottom+1) for column in range(left, right+1)]


def part_target(source, target):
    target = unquote(target)
    if any(character in target for character in ("\\", ":", "?", "#")):
        raise ValueError("Unsupported workbook relationship target")
    result = posixpath.normpath(target.lstrip("/") if target.startswith("/") else posixpath.join(posixpath.dirname(source), target))
    if result.startswith("../") or result in {"..", "."}:
        raise ValueError("Workbook relationship escapes its package")
    return result


def sheets_in(parts):
    workbook = parse(parts["xl/workbook.xml"])
    if workbook.documentElement.namespaceURI != NS:
        raise ValueError("Only transitional OOXML workbooks are supported")
    relations = parse(parts["xl/_rels/workbook.xml.rels"])
    if relations.documentElement.namespaceURI != REL:
        raise ValueError("Unsupported workbook relationship namespace")
    ids = [node.getAttribute("Id") for node in children(relations.documentElement)]
    if not all(ids) or len(ids) != len(set(ids)):
        raise ValueError("Workbook relationship identifiers must be unique")
    mapping = {node.getAttribute("Id"): node for node in children(relations.documentElement)}
    result = {}
    for sheet in children(child(workbook.documentElement, "sheets")):
        relation = mapping.get(sheet.getAttributeNS(DOC, "id"))
        if relation is None or relation.getAttribute("TargetMode") == "External" or relation.getAttribute("Type") != DOC + "/worksheet":
            raise ValueError("Non-worksheet/external workbook sheets are unsupported")
        part = part_target("xl/workbook.xml", relation.getAttribute("Target"))
        if part not in parts:
            raise ValueError("Worksheet part is missing")
        result[sheet.getAttribute("name")] = part
    if not result or len(result) != len(children(child(workbook.documentElement, "sheets"))) or len({name.casefold() for name in result}) != len(result):
        raise ValueError("Worksheet names must be unique")
    return workbook, result


def validate_formula(formula, sheet_name, sheet_names):
    """Parse a safe, local-reference formula subset without evaluating it."""
    if not formula.startswith("=") or not 1 < len(formula) <= 500:
        raise ValueError("Formulas must begin with = and contain at most 500 characters")
    tokens = [token for token in Tokenizer(formula).items if token.type != "WHITE-SPACE"]
    index, references = 0, []
    precedence = {"=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1, "&": 2, "+": 3, "-": 3, "*": 4, "/": 4, "^": 5}
    names = {name.casefold(): name for name in sheet_names}

    def expression(minimum=0):
        nonlocal index
        if index >= len(tokens):
            raise ValueError("Formula operand is missing")
        token = tokens[index]
        index += 1
        if token.type == "OPERATOR-PREFIX" and token.value in {"+", "-"}:
            expression(6)
        elif token.type == "PAREN" and token.subtype == "OPEN":
            expression()
            close("PAREN")
        elif token.type == "FUNC" and token.subtype == "OPEN":
            function = token.value[:-1].upper()
            if function not in FUNCTIONS:
                raise ValueError(f"Unsupported formula function: {function}")
            count = 0
            if index < len(tokens) and not (tokens[index].type == "FUNC" and tokens[index].subtype == "CLOSE"):
                while True:
                    expression()
                    count += 1
                    if index < len(tokens) and tokens[index].type == "SEP" and tokens[index].subtype == "ARG":
                        index += 1
                    else:
                        break
            close("FUNC")
            if count == 0 or (function in {"IFERROR", "ROUND", "ROUNDUP", "ROUNDDOWN"} and count != 2) or (function == "IF" and count not in {2, 3}):
                raise ValueError(f"Invalid argument count for {function}")
        elif token.type == "OPERAND":
            if token.subtype == "RANGE":
                value = token.value
                if any(character in value for character in ("[", "]", "|", "\\")):
                    raise ValueError("External, structured and executable formula references are unsupported")
                if "!" in value:
                    owner, value = value.rsplit("!", 1)
                    if owner.startswith("'") and owner.endswith("'"):
                        owner = owner[1:-1].replace("''", "'")
                else:
                    owner = sheet_name
                if owner.casefold() not in names:
                    raise ValueError("Formula references an unknown worksheet")
                references.append((names[owner.casefold()], native_bounds(value.replace("$", ""))))
            elif token.subtype == "NUMBER":
                if not math.isfinite(float(token.value)) or abs(float(token.value)) > 1e15:
                    raise ValueError("Formula constant exceeds supported limits")
            elif token.subtype not in {"TEXT", "LOGICAL"}:
                raise ValueError("Unsupported formula operand")
        else:
            raise ValueError("Unsupported formula syntax")
        while index < len(tokens):
            token = tokens[index]
            if token.type == "OPERATOR-POSTFIX" and token.value == "%":
                index += 1
            elif token.type == "OPERATOR-INFIX" and token.value in precedence and precedence[token.value] >= minimum:
                index += 1
                expression(precedence[token.value] + (0 if token.value == "^" else 1))
            else:
                break

    def close(kind):
        nonlocal index
        if index >= len(tokens) or tokens[index].type != kind or tokens[index].subtype != "CLOSE":
            raise ValueError("Formula parentheses are unbalanced")
        index += 1

    expression()
    if index != len(tokens):
        raise ValueError("Unexpected trailing formula tokens")
    return references


def cells_in(doc):
    if doc.documentElement.namespaceURI != NS:
        raise ValueError("Unsupported worksheet namespace")
    result = {}
    data = child(doc.documentElement, "sheetData")
    if data is None:
        raise ValueError("Worksheet has no sheetData")
    for row in children(data, "row"):
        for cell in children(row, "c"):
            if row.namespaceURI != NS or cell.namespaceURI != NS:
                raise ValueError("Unsupported worksheet cell namespace")
            address = cell.getAttribute("r").upper()
            native_bounds(address)
            if address in result:
                raise ValueError("Duplicate worksheet cell addresses")
            result[address] = cell
            if len(result) > 100000:
                raise ValueError("Worksheet exceeds the 100000-cell indexing limit")
    return result


def shared_strings(parts):
    if "xl/sharedStrings.xml" not in parts:
        return []
    return ["".join(text(node) if local(node) == "t" else text(child(node, "t")) if local(node) == "r" else ""
                    for node in children(item)) for item in children(parse(parts["xl/sharedStrings.xml"]).documentElement, "si")]


class Styles:
    order = ["numFmts", "fonts", "fills", "borders", "cellStyleXfs", "cellXfs", "cellStyles", "dxfs", "tableStyles", "colors", "extLst"]

    def __init__(self, raw):
        self.doc = parse(raw)
        self.root = self.doc.documentElement
        if self.root.namespaceURI != NS:
            raise ValueError("Unsupported styles namespace")
        self.fonts, self.xfs = child(self.root, "fonts"), child(self.root, "cellXfs")
        if self.fonts is None or self.xfs is None or not children(self.xfs):
            raise ValueError("Unsupported workbook styles")
        self.changed = False

    def summary(self, cell):
        index = int(cell.getAttribute("s") or 0) if cell is not None else 0
        xfs = children(self.xfs)
        if not 0 <= index < len(xfs):
            raise ValueError("Invalid cell style index")
        xf = xfs[index]
        font_id = int(xf.getAttribute("fontId") or 0)
        fonts = children(self.fonts)
        if not 0 <= font_id < len(fonts):
            raise ValueError("Invalid cell font index")
        bold = child(fonts[font_id], "b")
        custom = child(self.root, "numFmts")
        formats = {int(item.getAttribute("numFmtId")): item.getAttribute("formatCode") for item in children(custom)} if custom else {}
        number = int(xf.getAttribute("numFmtId") or 0)
        return dict(bold=bool(bold is not None and bold.getAttribute("val") not in {"0", "false"}),
                    number_format=formats.get(number, BUILTIN_FORMATS.get(number, f"format #{number}")))

    def apply(self, cell, formatting):
        index = int(cell.getAttribute("s") or 0)
        self.summary(cell)
        xf = children(self.xfs)[index].cloneNode(deep=True)
        if formatting.bold is not None:
            font = children(self.fonts)[int(xf.getAttribute("fontId") or 0)].cloneNode(deep=True)
            for node in children(font, "b"):
                font.removeChild(node)
            if formatting.bold:
                # Bold precedes the remaining font properties in the native schema.
                font.insertBefore(element(self.doc, "b", {"val": "1"}), font.firstChild)
            fonts = children(self.fonts)
            existing = next((i for i, item in enumerate(fonts) if item.toxml() == font.toxml()), None)
            if existing is None:
                existing = len(fonts)
                self.fonts.appendChild(font)
                self.fonts.setAttribute("count", str(existing + 1))
            xf.setAttribute("fontId", str(existing))
            xf.setAttribute("applyFont", "1")
        if formatting.number_format is not None:
            code = formatting.number_format
            if code not in FORMATS:
                raise ValueError("Unsupported number format")
            number = BUILTIN_FORMATS_REVERSE.get(code)
            if number is None:
                custom = child(self.root, "numFmts")
                if custom is None:
                    custom = element(self.doc, "numFmts", {"count": "0"})
                    ordered(self.root, custom, self.order)
                formats = children(custom)
                number = next((int(item.getAttribute("numFmtId")) for item in formats if item.getAttribute("formatCode") == code), None)
                if number is None:
                    number = max([163, *[int(item.getAttribute("numFmtId")) for item in formats]]) + 1
                    custom.appendChild(element(self.doc, "numFmt", {"numFmtId": number, "formatCode": code}))
                    custom.setAttribute("count", str(len(formats) + 1))
            xf.setAttribute("numFmtId", str(number))
            xf.setAttribute("applyNumberFormat", "1")
        xfs = children(self.xfs)
        found = next((i for i, item in enumerate(xfs) if item.toxml() == xf.toxml()), None)
        if found is None:
            found = len(xfs)
            self.xfs.appendChild(xf)
            self.xfs.setAttribute("count", str(found + 1))
        if found != index:
            cell.setAttribute("s", str(found))
            self.changed = True


def state(cell, strings, styles):
    value = None
    if cell is not None:
        formula = child(cell, "f")
        raw = text(child(cell, "v"))
        kind = cell.getAttribute("t")
        if formula is not None:
            value = dict(formula="=" + text(formula))
        elif kind == "inlineStr":
            value = text(child(cell, "is"))
        elif kind == "s":
            value = strings[int(raw)]
        elif kind == "b":
            value = raw == "1"
        elif kind in {"str", "e", "d"}:
            value = raw or None
        elif raw:
            number = float(raw)
            value = int(number) if number.is_integer() else number
    return dict(value=value, **styles.summary(cell))


def ensure_cell(doc, cells, address):
    if address in cells:
        return cells[address]
    data = child(doc.documentElement, "sheetData")
    column, row_index, _, _ = bounds(address)
    rows = children(data, "row")
    row = next((item for item in rows if int(item.getAttribute("r")) == row_index), None)
    if row is None:
        row = element(doc, "row", {"r": row_index})
        data.insertBefore(row, next((item for item in rows if int(item.getAttribute("r")) > row_index), None))
    if row.hasAttribute("spans"):
        row.removeAttribute("spans")
    cell = element(doc, "c", {"r": address})
    row.insertBefore(cell, next((item for item in children(row, "c") if native_bounds(item.getAttribute("r"))[0] > column), None))
    cells[address] = cell
    return cell


def set_value(doc, cell, value, formula=None):
    if any(cell.hasAttribute(attribute) for attribute in ("cm", "vm")) or any(local(node) not in {"f", "v", "is"} for node in children(cell)):
        raise ValueError("Editing rich/extended cell metadata is unsupported")
    inline = child(cell, "is")
    if inline is not None and children(inline, "r"):
        raise ValueError("Replacing rich-text cells is unsupported")
    for node in list(children(cell)):
        cell.removeChild(node)
    cell.removeAttribute("t") if cell.hasAttribute("t") else None
    if formula is not None:
        cell.appendChild(element(doc, "f", value=formula[1:]))
    elif isinstance(value, str):
        if len(value) > 1000 or any((ord(character) < 32 and character not in "\t\n\r")
                                  or 0xD800 <= ord(character) <= 0xDFFF or character in "\ufffe\uffff" for character in value):
            raise ValueError("Cell text exceeds 1000 characters or contains forbidden XML characters")
        cell.setAttribute("t", "inlineStr")
        inline = element(doc, "is")
        node = element(doc, "t", value=value)
        node.setAttributeNS("http://www.w3.org/XML/1998/namespace", "xml:space", "preserve")
        inline.appendChild(node)
        cell.appendChild(inline)
    elif isinstance(value, bool):
        cell.setAttribute("t", "b")
        cell.appendChild(element(doc, "v", value=int(value)))
    elif value is not None:
        if not math.isfinite(value) or abs(value) > 1e15:
            raise ValueError("Numeric cell value exceeds supported limits")
        cell.setAttribute("t", "n")
        cell.appendChild(element(doc, "v", value=value))


def save_package(before, parts):
    remaining = dict(parts)
    buffer = BytesIO()
    with ZipFile(BytesIO(before)) as source, ZipFile(buffer, "w", compression=ZIP_DEFLATED) as output:
        output.comment = source.comment
        for info in source.infolist():
            if info.filename in remaining:
                output.writestr(info, remaining.pop(info.filename))
        for name in sorted(remaining):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            output.writestr(info, remaining[name])
    result = buffer.getvalue()
    package(result)
    return result


def tables_in(parts, sheet_part):
    name = posixpath.join(posixpath.dirname(sheet_part), "_rels", posixpath.basename(sheet_part) + ".rels")
    if name not in parts:
        return []
    result = []
    for relationship in children(parse(parts[name]).documentElement):
        if relationship.getAttribute("Type").endswith("/table"):
            if relationship.getAttribute("TargetMode") == "External":
                raise ValueError("External table relationships are unsupported")
            table = parse(parts[part_target(sheet_part, relationship.getAttribute("Target"))]).documentElement
            result.append(table)
    return result


def add_sheet(parts, request):
    workbook, sheets = sheets_in(parts)
    if not request.create_sheet:
        if request.sheet_name not in sheets:
            raise ValueError(f"Worksheet {request.sheet_name!r} not found. Existing worksheet names: {list(sheets)!r}. "
                             "Use an exact existing name, or set create_sheet=true to explicitly add a new worksheet.")
        return sheets[request.sheet_name]
    if request.sheet_name.casefold() in {name.casefold() for name in sheets}:
        raise ValueError("A worksheet with that name already exists")
    if len(sheets) >= 50:
        raise ValueError("Workbook has reached the 50-sheet editing limit")
    index = 1
    while f"xl/worksheets/jarvisEdit{index}.xml" in parts:
        index += 1
    target = f"xl/worksheets/jarvisEdit{index}.xml"
    relationships = parse(parts["xl/_rels/workbook.xml.rels"])
    existing = {item.getAttribute("Id") for item in children(relationships.documentElement)}
    relation_id = f"jarvisEdit{index}"
    while relation_id in existing:
        relation_id += "x"
    sheet_id = max(int(item.getAttribute("sheetId")) for item in children(child(workbook.documentElement, "sheets"))) + 1
    if sheet_id >= 2**32:
        raise ValueError("Worksheet identifier exceeds limits")
    from xml.sax.saxutils import quoteattr
    parts["xl/workbook.xml"] = append_xml(parts["xl/workbook.xml"], "sheets",
        f'<sheet xmlns="{NS}" xmlns:r="{DOC}" name={quoteattr(request.sheet_name)} sheetId="{sheet_id}" r:id="{relation_id}"/>')
    parts["xl/_rels/workbook.xml.rels"] = append_xml(parts["xl/_rels/workbook.xml.rels"], "Relationships",
        f'<Relationship xmlns="{REL}" Id="{relation_id}" Type="{DOC}/worksheet" Target="/xl/worksheets/jarvisEdit{index}.xml"/>')
    parts["[Content_Types].xml"] = append_xml(parts["[Content_Types].xml"], "Types",
        f'<Override xmlns="{CT}" PartName="/{target}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
    parts[target] = f'<worksheet xmlns="{NS}" xmlns:r="{DOC}"><sheetData/></worksheet>'.encode()
    return target


def add_table(parts, doc, sheet_part, request, reference):
    from xml.sax.saxutils import quoteattr
    types = parse(parts["[Content_Types].xml"])
    if types.documentElement.namespaceURI != CT:
        raise ValueError("Unsupported content-type namespace")
    overrides = [item.getAttribute("PartName") for item in children(types.documentElement, "Override")]
    if len(overrides) != len(set(overrides)):
        raise ValueError("Duplicate workbook content-type overrides")
    workbook = parse(parts["xl/workbook.xml"])
    names = {item.getAttribute("name").casefold() for item in workbook.getElementsByTagNameNS(NS, "definedName")}
    identifiers = []
    for item in children(types.documentElement):
        if item.getAttribute("ContentType").endswith(".table+xml"):
            table = parse(parts[item.getAttribute("PartName").lstrip("/")]).documentElement
            names.update({table.getAttribute("name").casefold(), table.getAttribute("displayName").casefold()})
            identifiers.append(int(table.getAttribute("id")))
    index = 1
    while f"xl/tables/jarvisEdit{index}.xml" in parts or f"JarvisTable{index}".casefold() in names:
        index += 1
    name = request.table_name or f"JarvisTable{index}"
    if (not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]{0,63}", name) or re.fullmatch(r"[A-Za-z]{1,3}[1-9]\d*", name)
            or name.upper() in {"R", "C"} or re.fullmatch(r"R\d+C\d+", name, re.I) or name.casefold() in names):
        raise ValueError("Table name must be unique and must not be a cell reference")
    part = f"xl/tables/jarvisEdit{index}.xml"
    table_id = max(identifiers, default=0) + 1
    if table_id >= 2**32:
        raise ValueError("Table identifier exceeds limits")
    columns = "".join(f'<tableColumn id="{i}" name={quoteattr(header)}/>' for i, header in enumerate(request.values[0], 1))
    parts[part] = (f'<table xmlns="{NS}" id="{table_id}" name="{name}" displayName="{name}" ref="{reference}" totalsRowShown="0">'
        f'<autoFilter ref="{reference}"/><tableColumns count="{len(request.values[0])}">{columns}</tableColumns>'
        '<tableStyleInfo name="TableStyleMedium2" showFirstColumn="0" showLastColumn="0" showRowStripes="1" showColumnStripes="0"/></table>').encode()
    rel_part = posixpath.join(posixpath.dirname(sheet_part), "_rels", posixpath.basename(sheet_part) + ".rels")
    relationships = parse(parts.get(rel_part, f'<Relationships xmlns="{REL}"/>'.encode()))
    existing = {item.getAttribute("Id") for item in children(relationships.documentElement)}
    relation_id = f"jarvisTable{index}"
    while relation_id in existing:
        relation_id += "x"
    relationships.documentElement.appendChild(element(relationships, "Relationship", dict(
        Id=relation_id, Type=DOC + "/table", Target="/" + part)))
    parts[rel_part] = serialise(relationships)
    table_parts = child(doc.documentElement, "tableParts")
    if table_parts is None:
        table_parts = element(doc, "tableParts")
        before_ext = child(doc.documentElement, "extLst")
        doc.documentElement.insertBefore(table_parts, before_ext)
    node = element(doc, "tablePart")
    relationship_prefix = "jarvisRel" if doc.documentElement.prefix != "jarvisRel" else "jarvisRel2"
    node.setAttributeNS("http://www.w3.org/2000/xmlns/", "xmlns:" + relationship_prefix, DOC)
    node.setAttributeNS(DOC, relationship_prefix + ":id", relation_id)
    table_parts.appendChild(node)
    table_parts.setAttribute("count", str(len(children(table_parts))))
    parts["[Content_Types].xml"] = append_xml(parts["[Content_Types].xml"], "Types",
        f'<Override xmlns="{CT}" PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml"/>')
    return dict(name=name, range=reference, style="TableStyleMedium2")


def set_widths(doc, widths):
    if len(widths) > 20:
        raise ValueError("At most 20 column widths can be changed")
    if len({name.upper() for name in widths}) != len(widths):
        raise ValueError("Column width keys must be unique regardless of case")
    changes = []
    if not widths:
        return changes
    columns = child(doc.documentElement, "cols")
    if columns is None:
        columns = element(doc, "cols")
        doc.documentElement.insertBefore(columns, child(doc.documentElement, "sheetData"))
    for name, width in sorted(widths.items()):
        if not re.fullmatch(r"[A-Za-z]{1,3}", name) or not math.isfinite(width) or not 1 <= width <= 80:
            raise ValueError("Column widths must be between 1 and 80 characters")
        column = bounds(name + "1")[0]
        matches = [item for item in children(columns, "col") if int(item.getAttribute("min")) <= column <= int(item.getAttribute("max"))]
        if len(matches) > 1:
            raise ValueError("Overlapping existing column definitions are unsupported")
        old = matches[0] if matches else None
        old_width = old.getAttribute("width") if old is not None else None
        node = old.cloneNode(deep=True) if old is not None else element(doc, "col")
        if old is not None:
            first, last = int(old.getAttribute("min")), int(old.getAttribute("max"))
            for left, right in ((first, column-1), (column+1, last)):
                if left <= right:
                    remainder = old.cloneNode(deep=True)
                    remainder.setAttribute("min", str(left))
                    remainder.setAttribute("max", str(right))
                    columns.appendChild(remainder)
            columns.removeChild(old)
        node.setAttribute("min", str(column))
        node.setAttribute("max", str(column))
        node.setAttribute("width", str(width))
        node.setAttribute("customWidth", "1")
        columns.appendChild(node)
        changes.append(dict(column=name.upper(), before=old_width, after=width))
    for item in sorted(children(columns), key=lambda node: int(node.getAttribute("min"))):
        columns.appendChild(item)
    return changes


def invalidate_calculations(parts, docs, sheet_map):
    from openpyxl.formula.translate import Translator
    formulas, references, cleared = {}, {}, []
    for owner, part in sheet_map.items():
        if part not in docs:
            docs[part] = parse(parts[part])
        document = docs[part]
        cells = cells_in(document)
        shared = {}
        for address, cell in cells.items():
            formula = child(cell, "f")
            if formula is not None and formula.getAttribute("t") == "shared" and text(formula):
                shared[formula.getAttribute("si")] = (address, "=" + text(formula))
        for address, cell in cells.items():
            formula = child(cell, "f")
            if formula is None:
                continue
            kind = formula.getAttribute("t")
            if kind not in {"", "normal", "shared"}:
                raise ValueError("Array/data-table formulas are outside the supported editing profile")
            value = "=" + text(formula)
            if kind == "shared" and not text(formula):
                anchor, master = shared[formula.getAttribute("si")]
                value = Translator(master, origin=anchor).translate_formula(address)
            key = (owner, address)
            formulas[key] = cell
            references[key] = validate_formula(value, owner, sheet_map)
            if len(formulas) > MAX_FORMULAS:
                raise ValueError("Workbook exceeds the 2000-formula validation limit")
    edges, work = {}, 0
    for key, ranges in references.items():
        edges[key] = set()
        for owner, (left, top, right, bottom) in ranges:
            candidates = [node for node in formulas if node[0] == owner]
            work += len(candidates)
            if work > 200000:
                raise ValueError("Formula dependency checking exceeds the editing budget")
            for node in candidates:
                column, row, _, _ = native_bounds(node[1])
                if left <= column <= right and top <= row <= bottom:
                    edges[key].add(node)
    colours = {}
    for start in edges:
        if colours.get(start) == 2:
            continue
        colours[start] = 1
        stack = [(start, iter(edges[start]))]
        while stack:
            node, iterator = stack[-1]
            dependency = next(iterator, None)
            if dependency is None:
                colours[node] = 2
                stack.pop()
            elif colours.get(dependency) == 1:
                raise ValueError("Circular formula references are unsupported")
            elif colours.get(dependency) != 2:
                colours[dependency] = 1
                stack.append((dependency, iter(edges[dependency])))
    for (owner, address), cell in formulas.items():
        for cached in children(cell, "v"):
            if text(cached):
                cleared.append(dict(sheet=owner, cell=address, cached=text(cached)))
            cell.removeChild(cached)
    workbook = parse(parts["xl/workbook.xml"])
    calculation = child(workbook.documentElement, "calcPr")
    if calculation is None:
        calculation = element(workbook, "calcPr")
        order = ["fileVersion", "fileSharing", "workbookPr", "workbookProtection", "bookViews", "sheets", "functionGroups",
                 "externalReferences", "definedNames", "calcPr", "oleSize", "customWorkbookViews", "pivotCaches", "smartTagPr",
                 "smartTagTypes", "webPublishing", "fileRecoveryPr", "webPublishObjects", "extLst"]
        ordered(workbook.documentElement, calculation, order)
    old_mode = calculation.getAttribute("calcMode") or "auto"
    calculation.setAttribute("calcMode", "auto")
    calculation.setAttribute("fullCalcOnLoad", "1")
    calculation.setAttribute("forceFullCalc", "1")
    parts["xl/workbook.xml"] = serialise(workbook)
    relationships = parse(parts["xl/_rels/workbook.xml.rels"])
    removed = set()
    for relationship in list(children(relationships.documentElement)):
        if relationship.getAttribute("Type").endswith("/calcChain"):
            removed.add(part_target("xl/workbook.xml", relationship.getAttribute("Target")))
            relationships.documentElement.removeChild(relationship)
    if "xl/calcChain.xml" in parts:
        removed.add("xl/calcChain.xml")
    for name in removed:
        parts.pop(name, None)
    types = parse(parts["[Content_Types].xml"])
    for override in list(children(types.documentElement)):
        if override.getAttribute("PartName").lstrip("/") in removed:
            types.documentElement.removeChild(override)
    if removed:
        parts["xl/_rels/workbook.xml.rels"] = serialise(relationships)
        parts["[Content_Types].xml"] = serialise(types)
    return cleared, old_mode


def build_changes(before, request):
    request = WorksheetChanges.model_validate(request)
    if (not request.sheet_name.isprintable() or re.search(r"[\\/*?:\[\]]", request.sheet_name)
            or request.sheet_name.startswith("'") or request.sheet_name.endswith("'")):
        raise ValueError("Use a valid Excel worksheet name")
    original = package(before)
    if sum(len(value) for value in original.values()) > 8 * 1024 * 1024:
        raise ValueError("General editing is limited to 8 MiB of expanded workbook content")
    parts = dict(original)
    types = parse(parts["[Content_Types].xml"])
    if types.documentElement.namespaceURI != CT:
        raise ValueError("Unsupported content-type namespace")
    overrides = [item.getAttribute("PartName") for item in children(types.documentElement, "Override")]
    if len(overrides) != len(set(overrides)):
        raise ValueError("Duplicate workbook content-type overrides")
    if not any(item.getAttribute("ContentType") == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
               and item.getAttribute("PartName") == "/xl/workbook.xml" for item in children(types.documentElement)):
        raise ValueError("Only non-macro XLSX workbooks are supported")
    if any(any(marker in item.getAttribute("ContentType").casefold() for marker in ("digital-signature", "macroenabled", "vbaproject"))
           for item in children(types.documentElement)):
        raise ValueError("Signed or macro-enabled workbooks cannot be edited")
    workbook, _ = sheets_in(parts)
    protection = child(workbook.documentElement, "workbookProtection")
    if request.create_sheet and protection is not None and protection.getAttribute("lockStructure") in {"1", "true"}:
        raise ValueError("Workbook structure is protected")
    target = add_sheet(parts, request)
    _, sheet_map = sheets_in(parts)
    document = parse(parts[target])
    if document.documentElement.namespaceURI != NS:
        raise ValueError("Unsupported worksheet namespace")
    if child(document.documentElement, "sheetProtection") is not None:
        raise ValueError("Protected worksheets cannot be edited")
    cells = cells_in(document)
    styles = Styles(parts["xl/styles.xml"])
    strings = shared_strings(parts)
    start_column, start_row, end_column, end_row = bounds(request.start_cell)
    if start_column != end_column or start_row != end_row:
        raise ValueError("start_cell must be a single cell")
    values, formula_values, formatting = {}, {}, {}
    reference = None
    if request.values is not None:
        if not request.values or not request.values[0] or len(request.values[0]) > 20:
            raise ValueError("Supply a non-empty rectangular matrix, at most 20 columns wide")
        width = len(request.values[0])
        if any(len(row) != width for row in request.values):
            raise ValueError("Values must form a rectangular matrix")
        reference = f"{get_column_letter(start_column)}{start_row}:{get_column_letter(start_column+width-1)}{start_row+len(request.values)-1}"
        targets = addresses(reference)
        values = dict(zip(targets, [value for row in request.values for value in row]))
    for address, formula in request.formulas.items():
        address = address.upper()
        if len(addresses(address)) != 1:
            raise ValueError("Formula keys must be individual cells")
        if address in formula_values:
            raise ValueError("Duplicate formula cell")
        if address in values and values[address] not in (None, ""):
            raise ValueError("A formula cannot overwrite a non-empty supplied value in the same proposal")
        validate_formula(formula, request.sheet_name, sheet_map)
        formula_values[address] = formula
    for operation in request.formats:
        if operation.bold is None and operation.number_format is None:
            raise ValueError("Formatting needs bold and/or number_format")
        for address in addresses(operation.cell_range):
            formatting.setdefault(address, []).append(operation)
    affected = set(values) | set(formula_values) | set(formatting)
    if len(affected) > MAX_CELLS:
        raise ValueError("A proposal is limited to 200 distinct edited cells")
    content_cells = set(values) | set(formula_values)
    if "xl/sharedStrings.xml" in parts:
        rich_strings = {index for index, item in enumerate(children(parse(parts["xl/sharedStrings.xml"]).documentElement, "si"))
                        if children(item, "r") or children(item, "rPh")}
        for address in content_cells:
            cell = cells.get(address)
            if cell is not None and cell.getAttribute("t") == "s" and int(text(child(cell, "v"))) in rich_strings:
                raise ValueError("Replacing rich shared-string cells is unsupported")
    for merged in children(child(document.documentElement, "mergeCells")):
        left, top, right, bottom = native_bounds(merged.getAttribute("ref"))
        for address in affected:
            column, row, _, _ = bounds(address)
            if left <= column <= right and top <= row <= bottom:
                raise ValueError("Editing merged cells is unsupported")
    for cell in cells.values():
        formula = child(cell, "f")
        if formula is not None and formula.getAttribute("t") in {"shared", "array", "dataTable"}:
            reference_group = formula.getAttribute("ref") or cell.getAttribute("r")
            left, top, right, bottom = native_bounds(reference_group)
            if any(left <= bounds(address)[0] <= right and top <= bounds(address)[1] <= bottom for address in content_cells):
                raise ValueError("Overwriting shared/array/data-table formula groups is unsupported")
    existing_tables = tables_in(parts, target)
    for table in existing_tables:
        left, top, right, bottom = native_bounds(table.getAttribute("ref"))
        columns = children(child(table, "tableColumns"))
        for address in content_cells:
            column, row, _, _ = bounds(address)
            if left <= column <= right and top <= row <= bottom:
                old = state(cells.get(address), strings, styles)["value"]
                new = dict(formula=formula_values[address]) if address in formula_values else values[address]
                totals = int(table.getAttribute("totalsRowCount") or 0)
                if (row == top and new != old) or (totals and row > bottom-totals) or (column-left < len(columns) and child(columns[column-left], "calculatedColumnFormula") is not None):
                    raise ValueError("Changing existing table headers/calculated columns/totals is unsupported")
        if request.as_table and reference:
            new_left, new_top, new_right, new_bottom = bounds(reference)
            if not (new_right < left or new_left > right or new_bottom < top or new_top > bottom):
                raise ValueError("New tables cannot overlap existing tables")
    if request.as_table:
        if request.values is None or len(request.values) < 2:
            raise ValueError("A table requires headers and at least one data row")
        headers = request.values[0]
        if (any(not isinstance(value, str) or not value.strip() or len(value) > 255 for value in headers)
                or len({value.strip().casefold() for value in headers}) != len(headers)):
            raise ValueError("Table headers must be non-empty, unique strings of at most 255 characters")
        if any(bounds(address)[1] == start_row for address in formula_values):
            raise ValueError("Table headers cannot contain formulas")
    elif request.table_name is not None:
        raise ValueError("table_name requires as_table=true")
    previous = {address: state(cells.get(address), strings, styles) for address in affected}
    for address in sorted(affected, key=lambda item: (bounds(item)[1], bounds(item)[0])):
        cell = ensure_cell(document, cells, address)
        if address in formula_values:
            set_value(document, cell, None, formula_values[address])
        elif address in values:
            set_value(document, cell, values[address])
        for operation in formatting.get(address, []):
            styles.apply(cell, operation)
    changed_cells = [dict(cell=address, before=previous[address], after=state(cells.get(address), strings, styles))
                     for address in sorted(affected, key=lambda item: (bounds(item)[1], bounds(item)[0]))
                     if previous[address] != state(cells.get(address), strings, styles)]
    table = add_table(parts, document, target, request, reference) if request.as_table else None
    widths = set_widths(document, request.column_widths)
    if not changed_cells and not table and not widths and not request.create_sheet:
        raise ValueError("The proposal would make no meaningful changes")
    if affected:
        all_bounds = [native_bounds(address) for address in cells]
        original_dimension = child(document.documentElement, "dimension")
        if original_dimension is not None:
            all_bounds.append(native_bounds(original_dimension.getAttribute("ref")))
        left, top = min(item[0] for item in all_bounds), min(item[1] for item in all_bounds)
        right, bottom = max(item[2] for item in all_bounds), max(item[3] for item in all_bounds)
        dimension = child(document.documentElement, "dimension")
        if dimension is None:
            dimension = element(document, "dimension")
            ordered(document.documentElement, dimension, ["sheetPr", "dimension", "sheetViews", "sheetFormatPr", "cols", "sheetData"])
        dimension.setAttribute("ref", f"{get_column_letter(left)}{top}:{get_column_letter(right)}{bottom}")
    docs = {target: document}
    data_changed = any(item["before"]["value"] != item["after"]["value"] for item in changed_cells)
    recalculation_needed = data_changed or request.create_sheet or table is not None
    cleared, old_mode = [], None
    if recalculation_needed:
        if any(name.startswith("xl/externalLinks/") or name == "xl/connections.xml" for name in parts):
            raise ValueError("Data edits in workbooks with external links/connections are unsupported")
        cleared, old_mode = invalidate_calculations(parts, docs, sheet_map)
    dirty = {target} | {sheet_map[item["sheet"]] for item in cleared}
    for part in dirty:
        parts[part] = serialise(docs[part])
    if styles.changed:
        parts["xl/styles.xml"] = serialise(styles.doc)
    for name, value in parts.items():
        if name.endswith(".xml") and value != original.get(name):
            parse(value)
    after = save_package(before, parts)
    summary = dict(sheet=request.sheet_name, create_sheet=request.create_sheet, cells=changed_cells,
                   table=table, widths=widths, cleared_caches=cleared, recalculation=recalculation_needed,
                   previous_calculation_mode=old_mode,
                   changed_parts=sorted(name for name in set(parts) | set(original) if parts.get(name) != original.get(name)))
    return after, summary


def plan_request(plan):
    if set(plan) != {"version", "kind", "request"} or plan["version"] != 1 or plan["kind"] != "worksheet_changes":
        raise ValueError("Unsupported workbook plan version")
    return WorksheetChanges.model_validate(plan["request"])


def review_plan(before, after, plan):
    reverse = set(plan) == {"reverse_of"}
    inner = plan["reverse_of"] if reverse else plan
    request = plan_request(inner)
    expected, summary = build_changes(after if reverse else before, request)
    if expected != (before if reverse else after):
        raise ValueError("Workbook bytes do not match the exact stored edit plan")
    lines = [f"{'ROLL BACK' if reverse else 'EDIT'} worksheet: {summary['sheet']}"]
    if summary["create_sheet"]:
        lines.append("Remove this newly added worksheet." if reverse else "Create a new worksheet; existing worksheets are retained.")
    for item in summary["cells"]:
        old, new = (item["after"], item["before"]) if reverse else (item["before"], item["after"])
        lines.append(f"{summary['sheet']}!{item['cell']}: {old!r} -> {new!r}")
    if summary["table"]:
        lines.append(f"{'REMOVE' if reverse else 'ADD'} native Excel table: {summary['table']!r}")
    for item in summary["widths"]:
        old, new = (item["after"], item["before"]) if reverse else (item["before"], item["after"])
        lines.append(f"Column {item['column']} width: {old!r} -> {new!r}")
    if summary["recalculation"]:
        lines.append(f"Restore original calculation settings: mode auto -> {summary['previous_calculation_mode']}." if reverse else
                     f"Calculation mode: {summary['previous_calculation_mode']} -> auto; request full recalculation on opening in Excel.")
        lines.append("Formula caches are invalidated, not calculated by Jarvis." if not reverse else "Restore original cached results and calculation settings from the exact backup.")
    for item in summary["cleared_caches"]:
        change = f"cleared -> {item['cached']!r}" if reverse else f"{item['cached']!r} -> cleared"
        lines.append(f"Cached result {item['sheet']}!{item['cell']}: {change}")
    lines.append("Changed package parts: " + ", ".join(summary["changed_parts"]))
    lines.append("Unrelated package parts retain their contents. Excel calculation/rendering is not independently verified.")
    return "\n".join(lines) + "\n"


def create_workbook_edit_tools(project_id, session_id=None):
    @tool(response_format="content_and_artifact")
    def propose_workbook_changes(relative_path: RelativePath, changes: WorksheetChanges) -> tuple:
        """Propose custom XLSX tables, values, formulas and formatting; never saves directly.

        changes needs an exact sheet_name, or create_sheet for a new name. values is a rectangular matrix at start_cell;
        strings stay literal. formulas maps A1 addresses to =formulas (arithmetic/SUM/IF etc.). formats sets bold/number_format;
        column_widths uses column letters. as_table requires unique text headers and data. Max 200 cells, 50 rows, 20 columns.
        Human approval is required.

        Include only requested changes. Omit optional fields that are not needed:
        no formulas for ordinary values, no widths unless requested, no bold=false
        unless asked to remove bold. A changes fragment for F7=42 with two decimals:
        {"start_cell":"F7","values":[[42]],"formats":[{"cell_range":"F7","number_format":"0.00"}]}
        Supply the actual relative_path and sheet_name separately; this is only a fragment.
        For a named native table, include as_table=true and table_name.
        Put null in values at formula positions, then supply the formulas map.
        A sheet name in an example is not evidence about the target workbook.
        Use actual sheet names from the request/tool results. Never add a title
        row above table headers: every values row must have the same width.
        """
        try:
            from editing import _project, _snapshot, _store
            if not relative_path.casefold().endswith(".xlsx"):
                raise ValueError("Workbook changes require an existing .xlsx file")
            request = WorksheetChanges.model_validate(changes)
            _, before, metadata = _snapshot(_project(project_id), relative_path)
            after, summary = build_changes(before, request)
            plan = dict(version=1, kind="worksheet_changes", request=request.model_dump(exclude_none=True))
            proposal_id = _store(project_id, session_id, relative_path, before, after, metadata, workbook_plan=plan)
            return f"Workbook changes proposed for {request.sheet_name}. No workbook changed; human approval is required.", dict(
                ok=True, kind="edit_proposal", proposal_id=proposal_id, worksheet=request.sheet_name,
                changed_cells=len(summary["cells"]), recalculated=False)
        except Exception as exc:
            return f"Workbook proposal failed: {type(exc).__name__}: {exc}", {"ok": False}
    return [propose_workbook_changes]


def create_new_workbook_tool(project_id, session_id=None):
    @tool(response_format="content_and_artifact")
    def propose_new_workbook(relative_path: RelativePath, changes: WorksheetChanges) -> tuple:
        """Propose a new XLSX workbook inside the active project's main folder.

        Include its first worksheet name and requested values, formulas, table
        and formatting. The file is not created until the host reviews and
        separately approves the complete workbook proposal.
        """
        try:
            from openpyxl import Workbook
            from editing import _project, _store
            if not relative_path.casefold().endswith(".xlsx"):
                raise ValueError("New workbooks must use the .xlsx extension")
            request = WorksheetChanges.model_validate(changes)
            request = request.model_copy(update={"create_sheet": False})
            workbook = Workbook()
            workbook.active.title = request.sheet_name
            stream = BytesIO()
            workbook.save(stream)
            workbook.close()
            before = stream.getvalue()
            after, summary = build_changes(before, request)
            plan = dict(version=1, kind="worksheet_changes", request=request.model_dump(exclude_none=True))
            proposal_id = _store(project_id, session_id, relative_path, before, after, None,
                                 operation="create", workbook_plan=plan)
            return (f"New workbook proposal prepared for {relative_path}. "
                    "No file was created; human approval is required.",
                    dict(ok=True, kind="edit_proposal", proposal_id=proposal_id,
                         operation="create", worksheet=request.sheet_name,
                         changed_cells=len(summary["cells"]), recalculated=False))
        except Exception as exc:
            return f"New workbook proposal failed: {type(exc).__name__}: {exc}", {"ok": False}

    return propose_new_workbook
