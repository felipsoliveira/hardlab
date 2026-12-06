import re
import xml.etree.ElementTree as ET


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def resumo(texto):
    out = {"root_cml": False, "atoms": 0, "coordinates": 0, "elements": 0}
    try:
        root = ET.fromstring(texto)
    except (ET.ParseError, TypeError):
        return out
    ns = root.tag.split("}", 1)[0][1:] if root.tag.startswith("{") else ""
    out["root_cml"] = _local(root.tag) in {"module", "cml"} and ("cml" in ns.lower() or ns == "")
    for node in root.iter():
        if _local(node.tag) != "atom":
            continue
        out["atoms"] += 1
        if all(k in node.attrib for k in ("x3", "y3", "z3")):
            try:
                float(node.attrib["x3"]); float(node.attrib["y3"]); float(node.attrib["z3"])
            except ValueError:
                pass
            else:
                out["coordinates"] += 1
        if node.attrib.get("elementType"):
            out["elements"] += 1
    return out
