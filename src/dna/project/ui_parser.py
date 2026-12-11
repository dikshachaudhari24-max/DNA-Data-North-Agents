import xml.etree.ElementTree as ET
from pathlib import Path

from dna.core.exceptions import UIParsingError
from dna.project.models import UIInventory, WidgetInfo

MAX_UI_BYTES = 10 * 1024 * 1024


def parse_ui(path: Path) -> UIInventory:
    try:
        if path.stat().st_size > MAX_UI_BYTES:
            raise UIParsingError(f"UI file exceeds {MAX_UI_BYTES} byte limit: {path}")
        root = ET.parse(path).getroot()
        if root.tag != "ui":
            raise UIParsingError(f"Unsupported UI document root: {root.tag}")
        widgets: list[WidgetInfo] = []

        def visit(element: ET.Element, parent: str | None) -> None:
            for child in element:
                if child.tag == "widget":
                    name = child.get("name", "")
                    props: dict[str, str] = {}
                    for prop in child.findall("property"):
                        value = next(iter(prop), None)
                        if value is not None and value.text is not None:
                            props[prop.get("name", "")] = value.text
                    widgets.append(
                        WidgetInfo(
                            name,
                            child.get("class", ""),
                            props.get("text"),
                            parent,
                            str(path),
                            props,
                        )
                    )
                    visit(child, name)
                else:
                    visit(child, parent)

        visit(root, None)
        connections = [
            {
                tag: (child.text or "")
                for tag in ("sender", "signal", "receiver", "slot")
                if (child := conn.find(tag)) is not None
            }
            for conn in root.findall("connections/connection")
        ]
        return UIInventory(widgets, connections)
    except UIParsingError:
        raise
    except (OSError, ET.ParseError) as exc:
        raise UIParsingError(f"Unable to parse UI file {path}: {exc}") from exc
