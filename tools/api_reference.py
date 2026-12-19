"""Render a compact, deterministic Markdown reference from an OpenAPI document."""

import html
import json
from collections import defaultdict
from typing import Any
from urllib.parse import quote

Json = dict[str, Any]

METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
STATUS_DESCRIPTIONS = {
    "200": "Erfolgreich",
    "201": "Erstellt",
    "202": "Angenommen",
    "204": "Kein Inhalt",
    "400": "Ungültige Anfrage",
    "401": "Nicht authentifiziert",
    "403": "Zugriff verweigert",
    "404": "Nicht gefunden",
    "409": "Konflikt",
    "413": "Anfrage zu groß",
    "422": "Eingaben ungültig",
    "429": "Zu viele Anfragen",
    "500": "Interner Fehler",
    "503": "Dienst nicht verfügbar",
}
GENERATED_DESCRIPTIONS = {
    "Successful Response",
    "Accepted",
    "Created",
    "No Content",
    "Bad Request",
    "Unauthorized",
    "Forbidden",
    "Not Found",
    "Conflict",
    "Content Too Large",
    "Request Entity Too Large",
    "Unprocessable Content",
    "Unprocessable Entity",
    "Internal Server Error",
    "Service Unavailable",
    "Too Many Requests",
}
LOCATIONS = {"path": "Pfad", "query": "Abfrage", "header": "Header", "cookie": "Cookie"}


def _code(value: Any) -> str:
    return "`" + str(value).replace("`", "&#96;").replace("\n", " ") + "`"


def _cell(value: Any) -> str:
    return str(value).replace("|", r"\|").replace("\n", "<br>") or "–"


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(_cell(value) for value in row) + " |" for row in rows),
        "",
    ]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2)


def _pointer(document: Json, reference: str) -> Json:
    if not reference.startswith("#/"):
        return {}
    value: Any = document
    for part in reference[2:].split("/"):
        if not isinstance(value, dict):
            return {}
        value = value.get(part.replace("~1", "/").replace("~0", "~"))
    return value if isinstance(value, dict) else {}


def _resolve(document: Json, value: Json) -> Json:
    # Preserve siblings such as a field description alongside a reference.
    if "$ref" not in value:
        return value
    return {**_pointer(document, value["$ref"]), **{k: v for k, v in value.items() if k != "$ref"}}


def _model_anchor(name: str) -> str:
    return "modell-" + name


def _model_link(name: str) -> str:
    return f"[{_code(name)}](#{quote(_model_anchor(name), safe='-._~')})"


def _nullable(schema: Json, document: Json, seen: frozenset[str] = frozenset()) -> bool:
    if schema.get("nullable") is True or schema.get("type") == "null":
        return True
    if isinstance(schema.get("type"), list) and "null" in schema["type"]:
        return True
    reference = schema.get("$ref")
    if reference and reference not in seen:
        if _nullable(_pointer(document, reference), document, seen | {reference}):
            return True
    return any(
        _nullable(branch, document, seen)
        for key in ("anyOf", "oneOf")
        for branch in schema.get(key, [])
    )


def _type(schema: Json, *, nullable: bool = True) -> str:
    if "$ref" in schema:
        reference = schema["$ref"]
        if reference.startswith("#/components/schemas/"):
            return _model_link(reference.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~"))
        return _code(reference)
    for key in ("anyOf", "oneOf", "allOf"):
        if key in schema:
            branches = [
                branch for branch in schema[key] if nullable or branch.get("type") != "null"
            ]
            if not branches:
                return _code("null")
            separator = " + " if key == "allOf" else " oder "
            return separator.join(_type(branch) for branch in branches)
    kind = schema.get("type")
    if isinstance(kind, list):
        return " oder ".join(_code(item) for item in kind if nullable or item != "null") or _code(
            "null"
        )
    if kind == "array":
        return "Liste von " + _type(schema.get("items", {}))
    if kind:
        result = _code(kind)
        if schema.get("format"):
            result += " (" + _code(schema["format"]) + ")"
        return result
    return "beliebig"


def _constraints(schema: Json) -> str:
    parts: list[str] = []
    labels = {
        "minimum": "Minimum",
        "maximum": "Maximum",
        "exclusiveMinimum": "Größer als",
        "exclusiveMaximum": "Kleiner als",
        "multipleOf": "Vielfaches von",
        "minLength": "Mindestlänge",
        "maxLength": "Höchstlänge",
        "minItems": "Min. Einträge",
        "maxItems": "Max. Einträge",
        "minProperties": "Min. Felder",
        "maxProperties": "Max. Felder",
        "default": "Standard",
        "const": "Festwert",
    }
    for key, label in labels.items():
        if key in schema:
            value = json.dumps(schema[key], ensure_ascii=False, sort_keys=True)
            parts.append(f"{label} {_code(value)}")
    if "enum" in schema:
        parts.append(
            "Erlaubt " + ", ".join(_code(json.dumps(v, ensure_ascii=False)) for v in schema["enum"])
        )
    if "pattern" in schema:
        pattern = str(schema["pattern"])
        parts.append(
            "Muster " + _code(pattern) if len(pattern) <= 48 else "Muster im OpenAPI-Vertrag"
        )
    if schema.get("uniqueItems"):
        parts.append("Einträge eindeutig")
    if schema.get("readOnly"):
        parts.append("Nur Ausgabe")
    if schema.get("writeOnly"):
        parts.append("Nur Eingabe")
    if schema.get("deprecated"):
        parts.append("Veraltet")
    for key in ("anyOf", "oneOf", "allOf"):
        for branch in schema.get(key, []):
            details = _constraints(branch)
            if details != "–":
                parts.append(details)
    return " · ".join(dict.fromkeys(parts)) or "–"


def _examples(value: Json, document: Json) -> list[tuple[str, Any]]:
    result: list[tuple[str, Any]] = []
    if "example" in value:
        result.append(("Beispiel", value["example"]))
    examples = value.get("examples", [])
    if isinstance(examples, list):
        result.extend((f"Beispiel {i}", item) for i, item in enumerate(examples, 1))
    elif isinstance(examples, dict):
        for name, example in sorted(examples.items()):
            if isinstance(example, dict):
                example = _resolve(document, example)
                if "value" in example:
                    result.append((example.get("summary", name), example["value"]))
    return result


def _example_blocks(examples: list[tuple[str, Any]], media: str = "application/json") -> list[str]:
    lines: list[str] = []
    for label, value in examples:
        if label != "Beispiel":
            lines.extend([label, ""])
        if media == "application/json" or media.endswith("+json") or not isinstance(value, str):
            lines.extend(["```json", _json(value), "```", ""])
        else:
            lines.extend(["```text", value, "```", ""])
    return lines


def _field_table(schema: Json, document: Json) -> list[str]:
    rows: list[list[str]] = []
    required = schema.get("required", [])
    for name, field in sorted(schema.get("properties", {}).items()):
        examples = _examples(field, document)
        details = _constraints(field)
        if examples:
            example_text = ", ".join(
                _code(json.dumps(v, ensure_ascii=False, sort_keys=True)) for _, v in examples
            )
            details = ("" if details == "–" else details + " · ") + "Beispiel " + example_text
        rows.append(
            [
                _code(name),
                _type(field, nullable=False),
                "Ja" if name in required else "Nein",
                "Ja" if _nullable(field, document) else "Nein",
                field.get("description", "–"),
                details,
            ]
        )
    if not rows:
        return []
    return _table(["Feld", "Typ", "Pflicht", "Null", "Beschreibung", "Vorgaben"], rows)


def _parameters(path_item: Json, operation: Json, document: Json) -> list[str]:
    parameters: dict[tuple[str, str], Json] = {}
    for value in [*path_item.get("parameters", []), *operation.get("parameters", [])]:
        parameter = _resolve(document, value)
        parameters[(parameter.get("in", ""), parameter.get("name", ""))] = parameter
    rows: list[list[str]] = []
    for (location, name), parameter in sorted(parameters.items()):
        schema = parameter.get("schema", {})
        details = _constraints(schema)
        examples = _examples(parameter, document) or _examples(schema, document)
        if examples:
            values = ", ".join(
                _code(json.dumps(v, ensure_ascii=False, sort_keys=True)) for _, v in examples
            )
            details = ("" if details == "–" else details + " · ") + "Beispiel " + values
        if not schema and parameter.get("content"):
            type_text = ", ".join(
                _code(media) + " · " + _type(content.get("schema", {}))
                for media, content in sorted(parameter["content"].items())
            )
        else:
            type_text = _type(schema, nullable=False)
            if _nullable(schema, document) and schema.get("type") != "null":
                type_text += " oder `null`"
        rows.append(
            [
                _code(name),
                LOCATIONS.get(location, location),
                type_text,
                "Ja" if parameter.get("required") else "Nein",
                parameter.get("description", "–"),
                details,
            ]
        )
    return (
        _table(["Name", "Ort", "Typ", "Pflicht", "Beschreibung", "Vorgaben"], rows) if rows else []
    )


def _body(body: Json, document: Json) -> list[str]:
    body = _resolve(document, body)
    lines = ["**Anfragekörper**", ""]
    lines.append("Pflicht." if body.get("required") else "Optional.")
    if body.get("description"):
        lines.extend(["", body["description"]])
    lines.append("")
    rows = []
    examples_by_media: list[tuple[str, list[tuple[str, Any]]]] = []
    for media, content in sorted(body.get("content", {}).items()):
        schema = content.get("schema", {})
        rows.append(
            [_code(media), _type(schema), schema.get("description", "–"), _constraints(schema)]
        )
        examples = _examples(content, document) or _examples(schema, document)
        if not examples and "$ref" in schema:
            examples = _examples(_pointer(document, schema["$ref"]), document)
        examples_by_media.append((media, examples))
    if rows:
        lines.extend(_table(["Medientyp", "Schema", "Beschreibung", "Vorgaben"], rows))
    for media, content in sorted(body.get("content", {}).items()):
        schema = content.get("schema", {})
        if schema.get("properties"):
            lines.extend([f"Felder für {_code(media)}", ""])
            lines.extend(_field_table(schema, document))
            additional = schema.get("additionalProperties")
            if isinstance(additional, dict):
                details = _constraints(additional)
                suffix = " · " + details if details != "–" else ""
                lines.extend(["Weitere Felder", "", _type(additional) + suffix, ""])
    for media, examples in examples_by_media:
        if examples:
            title = "Beispiel" if len(examples) == 1 else "Beispiele"
            lines.extend([f"{title} für {_code(media)}", ""])
            lines.extend(_example_blocks(examples, media))
    return lines


def _responses(responses: Json, document: Json) -> list[str]:
    rows: list[list[str]] = []
    examples_by_status: list[tuple[str, str, list[tuple[str, Any]]]] = []
    for status, value in sorted(responses.items()):
        response = _resolve(document, value)
        description = response.get("description", "")
        if description in GENERATED_DESCRIPTIONS or not description:
            description = STATUS_DESCRIPTIONS.get(status, description or "–")
        headers = []
        for name, header in sorted(response.get("headers", {}).items()):
            header = _resolve(document, header)
            header_schema = header.get("schema", {})
            detail = _type(header_schema)
            constraints = _constraints(header_schema)
            if constraints != "–":
                detail += " · " + constraints
            if header.get("description"):
                detail += " · " + header["description"]
            headers.append(f"{_code(name)} ({detail})")
        content = response.get("content", {})
        if not content:
            rows.append([_code(status), description, "–", "–", "<br>".join(headers) or "–"])
        for media, entry in sorted(content.items()):
            rows.append(
                [
                    _code(status),
                    description,
                    _code(media),
                    _type(entry["schema"]) if "schema" in entry else "–",
                    "<br>".join(headers) or "–",
                ]
            )
            examples = _examples(entry, document)
            if examples:
                examples_by_status.append((status, media, examples))
    if not rows:
        return []
    lines = [
        "**Antworten**",
        "",
        *_table(["Status", "Bedeutung", "Medientyp", "Schema", "Header"], rows),
    ]
    for status, media, examples in examples_by_status:
        lines.extend([f"Beispiele für {_code(status)} und {_code(media)}", ""])
        lines.extend(_example_blocks(examples, media))
    return lines


def _security(operation: Json, document: Json) -> list[str]:
    security = operation.get("security", document.get("security", []))
    if not security:
        return []
    schemes = document.get("components", {}).get("securitySchemes", {})
    alternatives = []
    for requirement in security:
        items = []
        for name, scopes in sorted(requirement.items()):
            scheme = _resolve(document, schemes.get(name, {}))
            label = _code(scheme.get("name", name))
            if scheme.get("in"):
                location = str(scheme["in"])
                label += " (" + LOCATIONS.get(location, location) + ")"
            if scopes:
                label += " · " + ", ".join(_code(scope) for scope in scopes)
            items.append(label)
        alternatives.append(" und ".join(items) or "ohne Anmeldung")
    return ["**Anmeldung** " + " oder ".join(alternatives), ""]


def render_reference(schema: dict) -> str:
    """Render the supplied OpenAPI schema without fetching external resources."""
    document: Json = schema
    paths = document.get("paths", {})
    groups: dict[str, list[tuple[str, str, Json, Json, str]]] = defaultdict(list)
    index = 0
    for path, path_item in sorted(paths.items()):
        for method, operation in sorted(path_item.items()):
            if method not in METHODS:
                continue
            index += 1
            tag = (operation.get("tags") or ["Weitere Endpunkte"])[0]
            groups[tag].append((path, method, path_item, operation, f"operation-{index}"))

    info = document.get("info", {})
    lines = [
        "# API-Referenz",
        "",
        "<!-- Automatisch erzeugt mit just export. Änderungen an Routen und Modellen vornehmen. -->",
        "",
    ]
    if info.get("title"):
        lines.extend(
            [str(info["title"]) + (f" · {info['version']}" if info.get("version") else ""), ""]
        )
    if info.get("description"):
        lines.extend([info["description"], ""])
    models = document.get("components", {}).get("schemas", {})
    lines.extend(["## Übersicht", ""])
    for tag in sorted(groups):
        lines.append(f"- **{tag}**")
        for path, method, _, operation, anchor in groups[tag]:
            summary = operation.get("summary", "")
            suffix = f" · {summary}" if summary else ""
            lines.append(f"  - [{method.upper()} {path}](#{anchor}){suffix}")
    if models:
        lines.append("- **Modelle**")
        lines.append("  - " + " · ".join(_model_link(name) for name in sorted(models)))
    lines.append("")

    tags = {tag["name"]: tag for tag in document.get("tags", []) if "name" in tag}
    for tag in sorted(groups):
        lines.extend([f"## {tag}", ""])
        if tags.get(tag, {}).get("description"):
            lines.extend([tags[tag]["description"], ""])
        for path, method, path_item, operation, anchor in groups[tag]:
            lines.extend([f'<a id="{anchor}"></a>', "", f"### {method.upper()} {_code(path)}", ""])
            if operation.get("summary"):
                lines.extend([f"**{operation['summary']}**", ""])
            scope = operation.get("x-required-scope")
            if scope:
                lines.extend(["**Berechtigung** " + _code(scope), ""])
            description = operation.get("description", "")
            if scope:
                # The OpenAPI description also exposes the scope to interactive clients.
                description = description.removeprefix(f"Erforderliches Recht: `{scope}`.").lstrip()
            if description:
                lines.extend([description, ""])
            lines.extend(_security(operation, document))
            parameters = _parameters(path_item, operation, document)
            if parameters:
                lines.extend(["**Parameter**", "", *parameters])
            if "requestBody" in operation:
                lines.extend(_body(operation["requestBody"], document))
            lines.extend(_responses(operation.get("responses", {}), document))

    if models:
        lines.extend(["## Modelle", ""])
    for name, model in sorted(models.items()):
        anchor = html.escape(_model_anchor(name), quote=True)
        lines.extend([f'<a id="{anchor}"></a>', "", f"### {_code(name)}", ""])
        if model.get("description"):
            lines.extend([model["description"], ""])
        if model.get("properties"):
            lines.extend(_field_table(model, document))
        else:
            lines.extend([f"Typ {_type(model)}", ""])
        constraints = _constraints(model)
        if constraints != "–":
            lines.extend([f"Vorgaben {constraints}", ""])
        if model.get("additionalProperties") is False:
            lines.extend(["Weitere Felder sind nicht erlaubt.", ""])
        elif isinstance(model.get("additionalProperties"), dict):
            lines.extend(["Weitere Felder " + _type(model["additionalProperties"]), ""])
        lines.extend(_example_blocks(_examples(model, document)))
    return "\n".join(lines).rstrip() + "\n"
