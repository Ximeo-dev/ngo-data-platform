"""Read-only OData v4 collections over the published PostgreSQL views for Excel on Mac."""
from datetime import date, time
from decimal import Decimal
import json
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from .connectors_catalog import CATALOG


EDM = "http://docs.oasis-open.org/odata/ns/edm"
EDMX = "http://docs.oasis-open.org/odata/ns/edmx"
TYPES = {"text": "String", "date": "Date", "time": "TimeOfDay", "decimal": "Decimal",
         "integer": "Int64", "boolean": "Boolean"}


def metadata():
    # Declare the EDM namespace on Schema so its children inherit it in the document.
    root = ET.Element("edmx:Edmx", {"Version": "4.0", "xmlns:edmx": EDMX})
    services = ET.SubElement(root, "edmx:DataServices")
    schema = ET.SubElement(services, "Schema", {"xmlns": EDM, "Namespace": "Ryadom"})
    for name, view in CATALOG.items():
        entity = ET.SubElement(schema, "EntityType", {"Name": name + "_row"})
        key = ET.SubElement(entity, "Key")
        for field in view["keys"]:
            ET.SubElement(key, "PropertyRef", {"Name": field})
        for column in view["columns"]:
            kind, field = column["type"], column["name"]
            attrs = {"Name": field, "Type": "Edm." + TYPES[kind]}
            if field in view["keys"]:
                attrs["Nullable"] = "false"
            if kind == "decimal":
                attrs.update(Precision="18", Scale="2")
            ET.SubElement(entity, "Property", attrs)
    container = ET.SubElement(schema, "EntityContainer", {"Name": "Data"})
    for name in CATALOG:
        entity_set = ET.SubElement(container, "EntitySet", {"Name": name, "EntityType": "Ryadom." + name + "_row"})
        for restriction, property_name in (("FilterRestrictions", "Filterable"), ("ExpandRestrictions", "Expandable")):
            annotation = ET.SubElement(entity_set, "Annotation", {"Term": "Org.OData.Capabilities.V1." + restriction})
            record = ET.SubElement(annotation, "Record")
            ET.SubElement(record, "PropertyValue", {"Property": property_name, "Bool": "false"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _literal(value, kind, ieee754):
    if value is None:
        return "null"
    if kind == "decimal":
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("Ожидалось конечное число")
        raw = format(number, "f")
        return json.dumps(raw) if ieee754 else raw
    if kind == "integer":
        raw = str(int(value))
        return json.dumps(raw) if ieee754 else raw
    if isinstance(value, (date, time)):
        value = value.isoformat()
    return json.dumps(value, ensure_ascii=False)


def _top_or_skip(text):
    if not text.isascii() or not text.isdecimal():
        raise ValueError("Ожидалось целое неотрицательное число")
    return int(text)


def odata_response(path, query, read_view, *, feed_url="http://127.0.0.1:8765/odata/", accept=""):
    """Return HTTP status, content type and body. read_view accepts catalogue keys only."""
    feed_url = feed_url.rstrip("/") + "/"
    resource = unquote(path).removesuffix("/").removeprefix("/odata").strip("/")
    opts = {k: values[0] for k, values in query.items() if values}
    ieee754 = "ieee754compatible=true" in (opts.get("$format", "") + accept).lower()
    content_type = "application/json;odata.metadata=minimal;IEEE754Compatible=" + str(ieee754).lower()

    def dump(value):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()

    if not resource:
        return 200, content_type, dump({"@odata.context": feed_url + "$metadata",
            "value": [{"name": name, "kind": "EntitySet", "url": name} for name in CATALOG]})
    if resource == "$metadata":
        return 200, "application/xml; charset=utf-8", metadata()
    name = resource.removesuffix("/$count")
    if name not in CATALOG:
        return 404, content_type, dump({"error": {"code": "NotFound", "message": "Коллекция не найдена"}})
    view = CATALOG[name]
    fields = {c["name"]: c["type"] for c in view["columns"]}
    try:
        extra = set(opts) - {"$format", "$select", "$top", "$skip", "$count", "$orderby"}
        if extra:
            raise ValueError("Неподдерживаемые параметры OData: " + ", ".join(sorted(extra)))
        selected = list(fields) if opts.get("$select", "*") == "*" else [v.strip() for v in opts["$select"].split(",")]
        if not selected or len(set(selected)) != len(selected) or set(selected) - set(fields):
            raise ValueError("Неизвестный или повторяющийся столбец в $select")
        # Validate all query options before the database read.
        order = []
        if "$orderby" in opts:
            for term in opts["$orderby"].split(","):
                parts = term.split()
                if not parts or parts[0] not in fields or (len(parts) != 1 and
                        not (len(parts) == 2 and parts[1] in ("asc", "desc"))):
                    raise ValueError("Некорректное выражение $orderby")
                order.append((parts[0], parts[1:] == ["desc"]))
        start = _top_or_skip(opts.get("$skip", "0"))
        limit = _top_or_skip(opts["$top"]) if "$top" in opts else None
        if opts.get("$count", "false") not in ("true", "false"):
            raise ValueError("Параметр $count принимает true или false")
    except ValueError as exc:
        return 400, content_type, dump({"error": {"code": "InvalidQuery", "message": str(exc)}})
    rows = list(read_view(name))
    if resource.endswith("/$count"):
        return 200, "text/plain; charset=utf-8", str(len(rows)).encode()
    for field, descending in reversed(order):
        rows.sort(key=lambda r: (r[field] is not None, r[field]), reverse=descending)
    count = len(rows)
    rows = rows[start:] if limit is None else rows[start:start + limit]
    context = feed_url + "$metadata#" + name
    if "$select" in opts and opts["$select"] != "*":
        context += "(" + ",".join(selected) + ")"
    header = '"@odata.context":' + json.dumps(context)
    if opts.get("$count") == "true":
        header += ',"@odata.count":' + str(count)
    # Emit Decimal as an exact JSON numeric literal or string per IEEE754Compatible.
    field_tokens = [(json.dumps(field) + ":", field, fields[field]) for field in selected]
    entries = ["{" + ",".join(key + _literal(row[field], kind, ieee754) for key, field, kind in field_tokens) + "}"
               for row in rows]
    return 200, content_type, ("{" + header + ',"value":[' + ",".join(entries) + "]}").encode()
