"""Generate an Excel Power Query working book over the catalogue's current PostgreSQL rows.

The worksheet styles come from an authored XLSX template. Connections, query-table
destinations and the embedded M document follow SpreadsheetML and Microsoft's MS-QDEFF.
"""
from base64 import b64encode
from copy import deepcopy
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO
from pathlib import Path
import struct
from uuid import NAMESPACE_URL, uuid5
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from .connectors_catalog import CATALOG


VIEWS = {"payments": "FundPayments", "monthly_finance": "FundMonthly", "campaign_performance": "FundCampaigns"}
TEMPLATE = Path(__file__).resolve().parents[1] / "excel" / "workbook_template.xlsx"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT = "http://schemas.openxmlformats.org/package/2006/content-types"
CUSTOM = "http://schemas.openxmlformats.org/officeDocument/2006/customXml"
MASHUP = "http://schemas.microsoft.com/DataMashup"
X = "{" + MAIN + "}"
R = "{" + REL + "}"
BASE_DATE = date(1899, 12, 30)
FORMATS = "application/vnd.openxmlformats-officedocument.spreadsheetml."
ET.register_namespace("x", MAIN)
ET.register_namespace("r", REL)
ET.register_namespace("ds", CUSTOM)


def _xml(el):
    return ET.tostring(el, encoding="utf-8", xml_declaration=True)


def _sub(el, tag, **attrs):
    return ET.SubElement(el, X + tag, {k: str(v) for k, v in attrs.items()})


def _rel(parent, id_, kind, target):
    return ET.SubElement(parent, "{" + PACKAGE_REL + "}Relationship",
                         {"Id": id_, "Type": REL + "/" + kind, "Target": target})


def _relationship(kind, target):
    root = ET.Element("{" + PACKAGE_REL + "}Relationships")
    _rel(root, "rId1", kind, target)
    return _xml(root)


def _guid(name):
    return str(uuid5(NAMESPACE_URL, "urn:ryadom:office:" + name))


def _zip(parts):
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for name, value in parts.items():
            archive.writestr(name, value)
    return output.getvalue()


def _m_string(value):
    return '"' + value.replace("#", "#(#)").replace('"', '""') + '"'


def query_expression(view, mode, pg_server, database, feed_url):
    columns = CATALOG[view]["columns"]
    if mode == "postgres":
        source = (f'PostgreSQL.Database({_m_string(pg_server)}, {_m_string(database)}, '
                  '[CreateNavigationProperties=false])')
        table = f'Source{{[Schema="analytics",Item={_m_string(view)}]}}[Data]'
    elif mode == "mac":
        source = (f'OData.Feed({_m_string(feed_url.rstrip("/") + "/" + view)}, null, '
                  '[Implementation="2.0", ODataVersion=4, EnableBatch=false])')
        table = "Source"
    else:
        raise ValueError("Неизвестный источник Power Query")
    names = ", ".join(_m_string(c["name"]) for c in columns)
    labels = ",\n        ".join("{" + _m_string(c["name"]) + ", " + _m_string(c["label"]) + "}"
                               for c in columns)
    return (f"let\n    Source = {source},\n    Rows = {table},\n"
            f"    Columns = Table.SelectColumns(Rows, {{{names}}}),\n"
            f"    Labels = Table.RenameColumns(Columns, {{\n        {labels}\n    }})\nin\n    Labels")


def _block(value):
    return struct.pack("<I", len(value)) + value


def _postgres_mashup(pg_server, database):
    # MS-QDEFF 2.2, 2.3 and 2.5. Defaults in section 2.6 keep Excel's normal privacy prompt.
    section = "section Section1;\n\n" + "\n\n".join(
        "shared " + table + " = " + query_expression(view, "postgres", pg_server, database, "") + ";"
        for view, table in VIEWS.items())
    package = _zip({
        "[Content_Types].xml": f'<Types xmlns="{CONTENT}"><Default Extension="xml" ContentType="text/xml"/>'
                               '<Default Extension="m" ContentType="application/x-ms-m"/></Types>',
        "Config/Package.xml": b'<Package><Version>2.99.0.0</Version><MinVersion>2.21.0.0</MinVersion>'
                              b'<Culture>ru-RU</Culture></Package>',
        "Formulas/Section1.m": section.encode("utf-8-sig"),
    })
    meta = ET.Element("LocalPackageMetadataFile")
    items = ET.SubElement(meta, "Items")
    for name in [None, *VIEWS.values()]:
        item = ET.SubElement(items, "Item")
        loc = ET.SubElement(item, "ItemLocation")
        ET.SubElement(loc, "ItemType").text = "Formula" if name else "AllFormulas"
        ET.SubElement(loc, "ItemPath").text = "Section1/" + name if name else None
        entries = ET.SubElement(item, "StableEntries")
        if name:
            values = {"IsPrivate": "l0", "ResultType": "sTable", "FillEnabled": "l1",
                      "FillObjectType": "sTable", "FillToDataModelEnabled": "l0", "QueryID": "s" + _guid(name),
                      "FillTarget": "s" + name, "BufferNextRefresh": "l1", "NameUpdatedAfterFill": "l0"}
            for key, value in values.items():
                ET.SubElement(entries, "Entry", {"Type": key, "Value": value})
    permissions = b'<PermissionList><CanEvaluateFuturePackages>false</CanEvaluateFuturePackages>' \
                  b'<FirewallEnabled>true</FirewallEnabled></PermissionList>'
    metadata = bytes(4) + _block(_xml(meta)) + _block(b"")
    payload = bytes(4) + _block(package) + _block(permissions) + _block(metadata) + _block(b"\0")
    root = ET.Element("DataMashup", {"xmlns": MASHUP})
    root.text = b64encode(payload).decode("ascii")
    return _xml(root)


def _excel_value(value, field_type):
    if value is None:
        return None
    if field_type == "date":
        if isinstance(value, datetime):
            value = value.date()
        if not isinstance(value, date):
            value = date.fromisoformat(str(value)[:10])
        return (value - BASE_DATE).days
    if field_type == "time":
        if not isinstance(value, time):
            value = time.fromisoformat(str(value))
        return (value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6) / 86400
    return value


def _write(cell, value, formula=None):
    for child in list(cell):
        cell.remove(child)
    cell.attrib.pop("t", None)
    if formula:
        _sub(cell, "f").text = formula
    if value is None:
        if formula:  # Excel's cached empty string.
            cell.set("t", "str")
            _sub(cell, "v")
    elif isinstance(value, str) and not formula:
        cell.set("t", "inlineStr")
        _sub(_sub(cell, "is"), "t").text = value
    else:
        if isinstance(value, bool):
            cell.set("t", "b")
            value = int(value)
        _sub(cell, "v").text = str(value)


def _working_sheet(sheet, campaigns, mode, endpoint):
    table_name = "campaign_performance" if mode == "mac" else "FundCampaigns"
    def write(addr, val, formula=None):
        _write(sheet.find(f".//{X}c[@r='{addr}']"), val, formula)
    # The sample calculates donations per 100 visits. Traffic can arrive later than payments.
    with_visits = [r for r in campaigns if r["visits"] > 0]
    latest = max((str(r["month"])[:10] for r in (with_visits or campaigns)), default="2026-09-01")
    selected = sorted((r for r in campaigns if str(r["month"])[:10] == latest),
                      key=lambda r: (-r["visits"], r["campaign_id"]))
    campaign_ids = [r["campaign_id"] for r in selected]
    campaign = "medicine-1" if "medicine-1" in campaign_ids else next(iter(campaign_ids), "")
    rows = [r for r in selected if r["campaign_id"] == campaign]
    write("C5", _excel_value(latest, "date"))
    write("C6", campaign)
    visits = sum(r["visits"] for r in rows)
    online = sum(r["online_donations"] for r in rows)
    for addr, value, field in (("C9", visits, "Визиты"), ("C10", online, "Онлайн-пожертвования")):
        write(addr, value, f"SUMIFS({table_name}[{field}],{table_name}[Месяц],$C$5,"
                           f"{table_name}[Код кампании],$C$6)")
    write("C11", Decimal(100) * online / visits if visits else None, 'IF(C9=0,"",100*C10/C9)')
    connector = "PostgreSQL" if mode == "postgres" else "OData"
    write("B19", f"{connector} · {endpoint}")


def _fill_sheet(sheet, view, rows):
    data = sheet.find(X + "sheetData")
    template = data.find(f"{X}row[@r='7']")
    data.remove(template)
    columns = CATALOG[view]["columns"]
    for row_number, values in enumerate(rows, 7):
        row = deepcopy(template)
        row.set("r", str(row_number))
        for col_number, column in enumerate(columns, 2):
            col = chr(64 + col_number)
            cell = row.find(f"{X}c[@r='{col}7']")
            cell.set("r", col + str(row_number))
            _write(cell, _excel_value(values[column["name"]], column["type"]))
        data.append(row)
    table_parts = _sub(sheet, "tableParts", count=1)
    ET.SubElement(table_parts, X + "tablePart", {R + "id": "rId1"})
    return chr(65 + len(columns)), max(7, 6 + len(rows))


def _add_table(parts, types, view, rows, ix, mode):
    sheet_num = ix + 1
    sheet_path = f"xl/worksheets/sheet{sheet_num}.xml"
    sheet = ET.fromstring(parts[sheet_path])
    last_col, last_row = _fill_sheet(sheet, view, rows)
    parts[sheet_path] = _xml(sheet)
    title = view if mode == "mac" else VIEWS[view]
    fields = CATALOG[view]["columns"]
    ref = f"B6:{last_col}{last_row}"
    table = ET.Element(X + "table", {"id": str(ix), "name": title, "displayName": title,
                                      "tableType": "queryTable", "ref": ref, "totalsRowShown": "0"})
    _sub(table, "autoFilter", ref=ref)
    columns = _sub(table, "tableColumns", count=len(fields))
    query_path = f"xl/queryTables/queryTable{ix}.xml"
    if mode == "mac":
        query = ET.fromstring(parts[query_path])
    else:
        query = ET.Element(X + "queryTable", {"name": "ExternalData_" + str(ix), "backgroundRefresh": "0",
                           "connectionId": str(ix), "adjustColumnWidth": "0", "preserveFormatting": "1"})
        query_fields = _sub(_sub(query, "queryTableRefresh", nextId=len(fields) + 1),
                            "queryTableFields", count=len(fields))
        for j, field in enumerate(fields, 1):
            _sub(query_fields, "queryTableField", id=j, name=field["label"], tableColumnId=j)
        parts[query_path] = _xml(query)
    field_ids = {f.get("name"): f.get("id") for f in query.iter(X + "queryTableField")}
    for j, field in enumerate(fields, 1):
        _sub(columns, "tableColumn", id=j, name=field["label"], uniqueName=j, queryTableFieldId=field_ids[field["label"]])
    _sub(table, "tableStyleInfo", name="TableStyleLight9", showFirstColumn=0, showLastColumn=0,
         showRowStripes=1, showColumnStripes=0)
    table_path = f"xl/tables/table{ix}.xml"
    parts[table_path] = _xml(table)
    _override(types, query_path, FORMATS + "queryTable+xml")
    _override(types, table_path, FORMATS + "table+xml")
    parts[f"xl/worksheets/_rels/sheet{sheet_num}.xml.rels"] = _relationship("table", f"../tables/table{ix}.xml")
    parts[f"xl/tables/_rels/table{ix}.xml.rels"] = _relationship("queryTable", f"../queryTables/queryTable{ix}.xml")
    return query.get("name"), f"'{CATALOG[view]['title']}'!$B$6:${last_col}${last_row}"


def _override(types, path, mime):
    ET.SubElement(types, "{" + CONTENT + "}Override", {"PartName": "/" + path, "ContentType": mime})


def build_workbook(mode, read_view, *, pg_server="127.0.0.1:55432", database="ryadom",
                   feed_url="http://127.0.0.1:8765/odata/"):
    if mode not in ("postgres", "mac"):
        raise ValueError("Выберите подключение postgres или mac")
    if mode == "mac" and feed_url.rstrip("/") not in ("http://127.0.0.1:8765/odata", "http://localhost:8765/odata"):
        raise ValueError("Шаблон Excel для Mac использует порт 8765. Для другого порта выберите в Excel "
                         "«Получить данные → OData» и введите адрес " + feed_url)
    with ZipFile(TEMPLATE) as source:
        parts = {p: source.read(p) for p in source.namelist()}
    if mode == "mac":
        # Native Excel authored these OData queries and their privacy settings.
        with ZipFile(TEMPLATE.with_name("mac_queries.zip")) as native:
            parts.update((name, native.read(name)) for name in native.namelist())
    types = ET.fromstring(parts["[Content_Types].xml"])
    workbook = ET.fromstring(parts["xl/workbook.xml"])
    defined_names = _sub(workbook, "definedNames")
    connections = ET.Element(X + "connections")
    for ix, (view, table) in enumerate(VIEWS.items(), 1):
        rows = list(read_view(view))
        name, ref = _add_table(parts, types, view, rows, ix, mode)
        _sub(defined_names, "definedName", name=name, localSheetId=ix, hidden=1).text = ref
        if mode == "postgres":
            conn = _sub(connections, "connection", id=ix, name="Query - " + table, type=5, refreshedVersion=8,
                        keepAlive=1, saveData=1, background=0)
            _sub(conn, "dbPr", connection=f"Provider=Microsoft.Mashup.OleDb.1;Data Source=$Workbook$;Location={table}",
                 command="SELECT * FROM [" + table + "]", commandType=2)
        if view == "campaign_performance":
            sheet = ET.fromstring(parts["xl/worksheets/sheet1.xml"])
            endpoint = pg_server + "/" + database if mode == "postgres" else "http://127.0.0.1:8765/odata/"
            _working_sheet(sheet, rows, mode, endpoint)
            parts["xl/worksheets/sheet1.xml"] = _xml(sheet)
    _sub(workbook, "calcPr", calcId=191029, fullCalcOnLoad=1)
    parts["xl/workbook.xml"] = _xml(workbook)
    if mode == "postgres":
        parts["xl/connections.xml"] = _xml(connections)
        parts["customXml/item1.xml"] = _postgres_mashup(pg_server, database)
        props = ET.Element("{" + CUSTOM + "}datastoreItem", {"{" + CUSTOM + "}itemID": "{" + _guid("mashup") + "}"})
        refs = ET.SubElement(props, "{" + CUSTOM + "}schemaRefs")
        ET.SubElement(refs, "{" + CUSTOM + "}schemaRef", {"{" + CUSTOM + "}uri": MASHUP})
        parts["customXml/itemProps1.xml"] = _xml(props)
        parts["customXml/_rels/item1.xml.rels"] = _relationship("customXmlProps", "itemProps1.xml")
    _override(types, "xl/connections.xml", FORMATS + "connections+xml")
    # The template uses the workbook main-part MIME as its default XML type.
    _override(types, "customXml/item1.xml", "application/xml")
    _override(types, "customXml/itemProps1.xml", "application/vnd.openxmlformats-officedocument.customXmlProperties+xml")
    rels = ET.fromstring(parts["xl/_rels/workbook.xml.rels"])
    _rel(rels, "rIdPowerQueryConnections", "connections", "connections.xml")
    _rel(rels, "rIdPowerQueryMashup", "customXml", "../customXml/item1.xml")
    parts["xl/_rels/workbook.xml.rels"] = _xml(rels)
    parts["[Content_Types].xml"] = _xml(types)
    return _zip(parts)
