"""0 A.D. entity template inheritance, enough to know what each building can train.

Pure: callers pass `load(name) -> xml text | None`, so tests use small strings and
`tools/gen_catalog.py` reads the real 0.28.0 `public.zip`. Rules followed (CParamNode):

- `<Entity parent="a|b">`: load `b`, then apply `a` on top (mixins live in `mixins/`).
- Children merge by tag. `disable=""` removes a node, `replace=""` replaces it, `merge=""`
  only merges into a node the parent already has, `filtered=""` keeps only the listed children.
- `datatype="tokens"` text merges as a token list: `-x` removes `x`, other tokens are added.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from typing import Callable

Loader = Callable[[str], "str | None"]

PHASES = ("village", "town", "city")


@dataclass
class Node:
    """A resolved template node: text and child nodes by tag (mutable only while resolving)."""

    text: str = ""
    is_tokens: bool = False
    children: dict[str, "Node"] = field(default_factory=dict)

    def find(self, path: str) -> "Node | None":
        node: Node | None = self
        for part in path.split("/"):
            node = node.children.get(part) if node else None
        return node

    def tokens(self, path: str) -> tuple[str, ...]:
        node = self.find(path)
        return tuple(node.text.split()) if node else ()


def merge_tokens(base: str, layer: str) -> str:
    out = base.split()
    for token in layer.split():
        if token.startswith("-"):
            out = [t for t in out if t != token[1:]]
        elif token not in out:
            out.append(token)
    return " ".join(out)


NUMBER_OPS = ("add", "mul", "mul_round")


def apply_number_op(base: str, layer: str, op: str) -> str:
    """`<WalkSpeed op="add">1.3</WalkSpeed>`: the parent's number changed by this one (0 when the parent has none)."""
    try:
        left, right = float(base.strip() or 0), float(layer)
    except ValueError:
        return layer
    value = left + right if op == "add" else left * right
    if op == "mul_round":
        value = float(round(value))
    return str(int(value)) if value.is_integer() else repr(round(value, 6))


def apply_layer(base: Node, element: ElementTree.Element) -> Node:
    """`base` with one XML element applied on top (returns a new node)."""
    attributes = element.attrib
    if "replace" in attributes:
        base = Node()
    is_tokens = base.is_tokens or attributes.get("datatype") == "tokens"
    text = (element.text or "").strip()
    if is_tokens:
        merged_text = merge_tokens(base.text, text)
    elif attributes.get("op") in NUMBER_OPS and text:
        merged_text = apply_number_op(base.text, text, attributes["op"])
    else:
        merged_text = text if text else base.text
    children = dict(base.children)
    if "filtered" in attributes:
        children = {child.tag: children[child.tag] for child in element if child.tag in children}
    for child in element:
        if "disable" in child.attrib:
            children.pop(child.tag, None)
            continue
        if "merge" in child.attrib and child.tag not in children:
            continue
        children[child.tag] = apply_layer(children.get(child.tag, Node()), child)
    return Node(merged_text, is_tokens, children)


def resolve(name: str, load: Loader, cache: dict[str, Node | None] | None = None) -> Node | None:
    """The fully inherited template `name` (e.g. "units/rome/infantry_spearman_b"), or None."""
    cache = {} if cache is None else cache
    if name in cache:
        return cache[name]
    cache[name] = None  # guards against cycles
    text = load(name)
    if text is None:
        return None
    root = ElementTree.fromstring(text)
    parents = [p for p in root.attrib.get("parent", "").split("|") if p]
    node = Node()
    if parents:
        base = resolve(parents[-1], load, cache) or Node()
        node = base
        for mixin in reversed(parents[:-1]):
            mixin_root_text = load(f"mixins/{mixin}") or load(mixin)
            if mixin_root_text is not None:
                node = apply_layer(node, ElementTree.fromstring(mixin_root_text))
    node = apply_layer(node, root)
    cache[name] = node
    return node


def required_phase(techs: tuple[str, ...]) -> str:
    """The latest phase among required techs ("village", "town", "city"), or "tech:<name>"."""
    phase = "village"
    for tech in techs:
        if tech.startswith("phase_city"):
            phase = "city"
        elif tech.startswith("phase_town") and phase != "city":
            phase = "town"
        elif not tech.startswith("phase_village"):
            return f"tech:{tech}"
    return phase


def phase_rank(phase: str) -> int:
    return PHASES.index(phase) if phase in PHASES else len(PHASES)


def node_phase(node: Node) -> str:
    requirements = node.find("Identity/Requirements")
    if requirements is None:
        return "village"
    techs: list[str] = []
    stack = [requirements]
    while stack:
        current = stack.pop()
        if current.is_tokens:
            techs.extend(current.text.split())
        stack.extend(current.children.values())
    return required_phase(tuple(techs))


def civ_trainers(civ: str, load: Loader, cache: dict[str, Node | None] | None = None) -> dict[str, dict]:
    """Every building `civ` can have (its civic centre + what its citizens build) that trains units:
    {building: {"phase": p, "trains": {unit: unit_phase}}}, phases as in `required_phase`."""
    cache = {} if cache is None else cache
    citizen = resolve(f"units/{civ}/support_civilian", load, cache) or resolve(f"units/{civ}/support_female_citizen", load, cache)
    buildable = citizen.tokens("Builder/Entities") if citizen else ()
    buildings = [f"structures/{civ}/civil_centre", *(b.replace("{civ}", civ).replace("{native}", civ) for b in buildable)]
    out: dict[str, dict] = {}
    for building in dict.fromkeys(buildings):
        node = resolve(building, load, cache)
        if node is None:
            continue
        trains: dict[str, str] = {}
        for unit in node.tokens("Trainer/Entities"):
            unit = unit.replace("{civ}", civ).replace("{native}", civ)
            unit_node = resolve(unit, load, cache)
            if unit_node is not None:
                trains[unit] = node_phase(unit_node)
        if trains:
            out[building] = {"phase": node_phase(node), "trains": trains}
    return out
