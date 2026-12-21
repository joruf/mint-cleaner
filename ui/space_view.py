#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Notebook tabs that show where the freeable space is: a sunburst chart and an
expandable folder list. Both read the same SpaceNode tree.
"""

import colorsys
import math
import os
import tkinter as tk
from tkinter import ttk
from typing import Callable, Dict, List, Optional, Tuple

from services.space_tree import SpaceNode

CHART_TAB_TITLE = "Chart"
LIST_TAB_TITLE = "List"

# Hue per branch: system blue, user orange.
BRANCH_HUES = (210, 28)
HOVER_STEPS = 5
HOVER_STEP_MS = 30
HOVER_GROWTH = 0.045  # fraction of the outer radius a hovered segment grows
HOVER_LIGHTEN = 0.18
MAX_RINGS = 4
MIN_SWEEP_DEGREES = 0.6
CENTER_FRACTION = 0.2


def lighten(color: str, amount: float) -> str:
    """
    Mix a #rrggbb color with white.

    :param color: Color as #rrggbb.
    :param amount: 0 keeps the color, 1 gives white.
    :return: Lightened color as #rrggbb.
    """
    channels = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02x%02x%02x" % tuple(int(c + (255 - c) * amount) for c in channels)


def node_color(node: SpaceNode, siblings_index: int = 0) -> str:
    """
    Pick the fill color of a node from its branch and depth.

    :param node: Node to color.
    :param siblings_index: Position among its siblings, shifts the hue a bit.
    :return: Color as #rrggbb.
    """
    top = node
    while top.parent is not None and top.parent.parent is not None:
        top = top.parent
    index = 0
    if top.parent is not None:
        index = top.parent.children.index(top) if top in top.parent.children else 0
    hue = (BRANCH_HUES[index % len(BRANCH_HUES)] + (siblings_index % 5) * 7) / 360.0
    lightness = min(0.72, 0.42 + 0.07 * max(node.depth() - 1, 0))
    red, green, blue = colorsys.hls_to_rgb(hue, lightness, 0.55)
    return "#%02x%02x%02x" % (int(red * 255), int(green * 255), int(blue * 255))


def _shorten(name: str, limit: int = 26) -> str:
    """
    Cut a long folder name in the middle so it fits the legend.

    :param name: Folder name or relative path.
    :param limit: Maximum length of the result.
    :return: The name, shortened with "..." when needed.
    """
    if len(name) <= limit:
        return name
    keep = (limit - 3) // 2
    return f"{name[:keep]}...{name[-keep:]}"


class SpaceChart(ttk.Frame):
    """
    Sunburst chart on a canvas: inner ring the two branches, outward the folders.

    A click shows path and size, a double click zooms into a segment, a click on
    the center goes one level up.
    """

    def __init__(self, master: tk.Misc, fmt: Callable[[int], str]) -> None:
        """
        Build the canvas, the info line and the legend.

        :param master: Parent widget.
        :param fmt: Formats a byte count for display.
        """
        super().__init__(master, padding=6)
        self._fmt = fmt
        self._tree: Optional[SpaceNode] = None
        self._view: Optional[SpaceNode] = None
        self._segments: List[Tuple[float, float, int, SpaceNode]] = []
        self._geometry = (0.0, 0.0, 0.0)
        # Per drawn segment: arc item id, geometry and color, used by the hover.
        self._arcs: Dict[int, Dict[str, float]] = {}
        self._hover_node: Optional[SpaceNode] = None
        self._progress: Dict[int, float] = {}
        self._animation: Optional[str] = None

        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, background="#f4f3f0")
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.legend = ttk.Frame(self, padding=(12, 0, 0, 0))
        self.legend.grid(row=0, column=1, sticky="nsew")
        self.info_var = tk.StringVar(master=self, value="")
        ttk.Label(self, textvariable=self.info_var, relief="sunken", padding=(6, 3)).grid(
            row=1, column=0, sticky="ew", pady=(4, 0)
        )
        self.columnconfigure(0, weight=3)
        self.columnconfigure(1, weight=2)
        self.rowconfigure(0, weight=1)

        self.canvas.bind("<Configure>", lambda _event: self.redraw())
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda _event: self._set_hover(None))

    def show(self, root: SpaceNode) -> None:
        """
        Show a new tree, starting at its root.

        :param root: Root node of the tree.
        """
        self._tree = root
        self._view = root
        self.redraw()

    def redraw(self) -> None:
        """Draw the rings of the current view and rebuild the legend."""
        if self._animation is not None:
            self.after_cancel(self._animation)
            self._animation = None
        self.canvas.delete("all")
        self._segments = []
        self._arcs = {}
        self._progress = {}
        self._hover_node = None
        self.canvas.configure(cursor="")
        view = self._view
        width = max(self.canvas.winfo_width(), 120)
        height = max(self.canvas.winfo_height(), 120)
        if view is None or view.size <= 0:
            self.canvas.create_text(
                width / 2, height / 2, text="Nothing selected that could be freed.", fill="#666666"
            )
            self.info_var.set("")
            self._fill_legend(None)
            return

        cx, cy = width / 2, height / 2
        radius = min(width, height) / 2 - 6
        center = radius * CENTER_FRACTION
        ring = (radius - center) / MAX_RINGS
        self._geometry = (cx, cy, center)
        self._draw_children(view, 0.0, 360.0, 0, cx, cy, center, ring)

        self.canvas.create_oval(
            cx - center + 2, cy - center + 2, cx + center - 2, cy + center - 2,
            fill="#e8e6e1", outline="#b9b7b0",
        )
        self.canvas.create_text(
            cx, cy - 8, text=self._fmt(view.size), font=("Segoe UI", 10, "bold")
        )
        self.canvas.create_text(
            cx, cy + 9, text="to free" if view is self._tree else "(click: up)",
            font=("Segoe UI", 8), fill="#555555",
        )
        self._fill_legend(view)
        self.info_var.set(
            "Click: details   Double click: zoom in   Center: up"
        )

    def _draw_children(
        self, node: SpaceNode, start: float, sweep: float, level: int,
        cx: float, cy: float, center: float, ring: float,
    ) -> None:
        """
        Draw the children of a node as one ring and recurse outward.

        :param node: Parent whose children are drawn.
        :param start: Start angle in degrees, clockwise from 12 o'clock.
        :param sweep: Angle in degrees the parent covers.
        :param level: Ring index, 0 is the innermost.
        :param cx: Center x.
        :param cy: Center y.
        :param center: Radius of the empty middle.
        :param ring: Thickness of one ring.
        """
        if level >= MAX_RINGS or node.size <= 0:
            return
        angle = start
        for index, child in enumerate(node.children):
            span = sweep * child.size / node.size
            if span >= MIN_SWEEP_DEGREES:
                inner = center + level * ring
                mid = inner + ring / 2
                color = node_color(child, index)
                item = self.canvas.create_arc(
                    cx - mid, cy - mid, cx + mid, cy + mid,
                    start=90 - angle, extent=-min(span, 359.99),
                    style=tk.ARC, width=ring - 1, outline=color,
                )
                self._arcs[id(child)] = {
                    "item": item, "cx": cx, "cy": cy, "mid": mid, "ring": ring, "color": color,
                }
                if span > 1.0:
                    self.canvas.create_arc(
                        cx - inner, cy - inner, cx + inner, cy + inner,
                        start=90 - angle, extent=-min(span, 359.99),
                        style=tk.ARC, width=1, outline="#ffffff",
                    )
                self._segments.append((angle, angle + span, level, child))
                self._draw_children(child, angle, span, level + 1, cx, cy, center, ring)
            angle += span

    def _fill_legend(self, view: Optional[SpaceNode]) -> None:
        """
        List the first two levels beside the chart.

        :param view: Node whose children are listed, None clears the legend.
        """
        for widget in self.legend.winfo_children():
            widget.destroy()
        if view is None:
            return
        for index, child in enumerate(view.children[:12]):
            line = ttk.Frame(self.legend)
            line.pack(fill=tk.X, pady=(6, 0))
            tk.Label(line, width=2, background=node_color(child, index)).pack(side=tk.LEFT, padx=(0, 6))
            ttk.Label(line, text=f"{_shorten(child.name)}  {self._fmt(child.size)}", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
            for sub_index, sub in enumerate(child.children[:6]):
                ttk.Label(
                    self.legend, text=f"{_shorten(sub.name)}  {self._fmt(sub.size)}", padding=(24, 0, 0, 0),
                ).pack(anchor="w")

    def segment_at(self, x: float, y: float) -> Optional[SpaceNode]:
        """
        Find the node under a canvas point.

        :param x: Canvas x.
        :param y: Canvas y.
        :return: The node, or None for the middle and empty space.
        """
        cx, cy, center = self._geometry
        dx, dy = x - cx, y - cy
        distance = math.hypot(dx, dy)
        if distance < center or not self._segments:
            return None
        width = max(self.canvas.winfo_width(), 120)
        height = max(self.canvas.winfo_height(), 120)
        ring = (min(width, height) / 2 - 6 - center) / MAX_RINGS
        level = int((distance - center) // ring)
        angle = math.degrees(math.atan2(dx, -dy)) % 360.0
        for begin, end, seg_level, node in self._segments:
            if seg_level == level and begin <= angle < end:
                return node
        return None

    def _on_motion(self, event: tk.Event) -> None:
        """Highlight the segment under the pointer and show its details."""
        cx, cy, center = self._geometry
        over_center = (
            self._view is not None and self._view.parent is not None
            and math.hypot(event.x - cx, event.y - cy) < center
        )
        node = self.segment_at(event.x, event.y)
        self.canvas.configure(cursor="hand2" if node is not None or over_center else "")
        self._set_hover(node)

    def _set_hover(self, node: Optional[SpaceNode]) -> None:
        """
        Switch the highlighted segment and start the grow animation.

        :param node: Segment under the pointer, None when there is none.
        """
        if node is self._hover_node:
            return
        self._hover_node = node
        if node is not None:
            self.info_var.set(f"{node.path or node.name}   {self._fmt(node.size)}")
            item = self._arcs.get(id(node))
            if item is not None:
                self.canvas.tag_raise(int(item["item"]))
        if self._animation is None:
            self._animation = self.after(HOVER_STEP_MS, self._animate)

    def _animate(self) -> None:
        """Move every segment one step towards its hovered or resting look."""
        self._animation = None
        busy = False
        for key, arc in self._arcs.items():
            target = 1.0 if self._hover_node is not None and key == id(self._hover_node) else 0.0
            now = self._progress.get(key, 0.0)
            if now == target:
                continue
            now = min(target, now + 1.0 / HOVER_STEPS) if target > now else max(target, now - 1.0 / HOVER_STEPS)
            self._progress[key] = now
            busy = busy or now != target
            grow = HOVER_GROWTH * (arc["mid"] + arc["ring"] / 2) * now
            mid = arc["mid"] + grow / 2
            try:
                self.canvas.coords(
                    int(arc["item"]),
                    arc["cx"] - mid, arc["cy"] - mid, arc["cx"] + mid, arc["cy"] + mid,
                )
                self.canvas.itemconfigure(
                    int(arc["item"]), width=arc["ring"] - 1 + grow,
                    outline=lighten(str(arc["color"]), HOVER_LIGHTEN * now),
                )
            except tk.TclError:
                return
        if busy:
            self._animation = self.after(HOVER_STEP_MS, self._animate)

    def _on_click(self, event: tk.Event) -> None:
        """Show the clicked segment, or go up when the middle is clicked."""
        cx, cy, center = self._geometry
        if self._view is not None and math.hypot(event.x - cx, event.y - cy) < center:
            if self._view.parent is not None:
                self._view = self._view.parent
                self.redraw()
            return
        node = self.segment_at(event.x, event.y)
        if node is not None:
            self.info_var.set(f"{node.path or node.name}   {self._fmt(node.size)}")

    def _on_double_click(self, event: tk.Event) -> None:
        """Zoom into the segment under the pointer."""
        node = self.segment_at(event.x, event.y)
        if node is not None and node.children:
            self._view = node
            self.redraw()


class SpaceList(ttk.Frame):
    """
    Expandable folder list with size and share, sortable by column.
    """

    def __init__(self, master: tk.Misc, fmt: Callable[[int], str]) -> None:
        """
        Build the tree view with its scrollbar.

        :param master: Parent widget.
        :param fmt: Formats a byte count for display.
        """
        super().__init__(master, padding=6)
        self._fmt = fmt
        self._tree: Optional[SpaceNode] = None
        self._nodes: Dict[str, SpaceNode] = {}
        self._sort: Tuple[str, bool] = ("size", True)

        self.tree = ttk.Treeview(self, columns=("size", "share"), selectmode="browse")
        scrollbar = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.heading("#0", text="Folder", command=lambda: self._sort_by("name"))
        self.tree.heading("size", text="Size", command=lambda: self._sort_by("size"))
        self.tree.heading("share", text="Share", command=lambda: self._sort_by("size"))
        self.tree.column("#0", width=420, stretch=True)
        self.tree.column("size", width=100, anchor="e", stretch=False)
        self.tree.column("share", width=70, anchor="e", stretch=False)
        self.tree.tag_configure("branch", font=("Segoe UI", 10, "bold"))
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        ttk.Label(
            self,
            text="Arrow or double click opens a folder. Click a heading to sort.",
            style="Hint.TLabel",
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

    def show(self, root: SpaceNode) -> None:
        """
        Fill the list from a tree, keeping the folders the user opened.

        :param root: Root node of the tree.
        """
        self._tree = root
        opened = {
            self._nodes[iid].path
            for iid in self._nodes
            if self.tree.exists(iid) and self.tree.item(iid, "open")
        }
        self.tree.delete(*self.tree.get_children())
        self._nodes = {}
        for child in self._ordered(root.children):
            self._insert("", child, root.size, opened, first_open=True)

    def _ordered(self, nodes: List[SpaceNode]) -> List[SpaceNode]:
        """
        Sort sibling nodes by the current column.

        :param nodes: Siblings.
        :return: Sorted copy.
        """
        column, descending = self._sort
        if column == "name":
            return sorted(nodes, key=lambda node: node.name.lower(), reverse=not descending)
        return sorted(nodes, key=lambda node: node.size, reverse=descending)

    def _insert(
        self, parent: str, node: SpaceNode, total: int, opened: set, first_open: bool = False,
    ) -> None:
        """
        Insert a node and its children.

        :param parent: Tree item id of the parent, empty for the top level.
        :param node: Node to insert.
        :param total: Size the share column refers to.
        :param opened: Paths that were open before the refresh.
        :param first_open: Open this node when nothing was open before.
        """
        share = f"{round(100 * node.size / total)} %" if total else ""
        iid = self.tree.insert(
            parent, tk.END, text=node.name, values=(self._fmt(node.size), share),
            open=(node.path in opened) or (first_open and not opened),
            tags=("branch",) if parent == "" else (),
        )
        self._nodes[iid] = node
        for child in self._ordered(node.children):
            self._insert(iid, child, total, opened)

    def _sort_by(self, column: str) -> None:
        """
        Sort by a column, a second click on the same column reverses it.

        :param column: "name" or "size".
        """
        current, descending = self._sort
        self._sort = (column, not descending if column == current else column == "size")
        if self._tree is not None:
            self.show(self._tree)
