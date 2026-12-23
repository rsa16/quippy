"""Headless fake platform and renderer backends for tests."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from ..geometry import BoxConstraints, Direction, Rect, Size
from ..platform.events import CloseEvent, ResizeEvent, ScaleEvent
from ..rendering import PresentOutcome, RenderOutcome
from ..style import Color, TextStyle
from ..widgets.text import ParagraphOptions, TextAlign, TextOverflow


def _physical_extent(
    width: float,
    height: float,
    scale: float,
    physical_width: float | None,
    physical_height: float | None,
) -> tuple[float, float]:
    resolved_width = float(physical_width) if physical_width is not None else width * scale
    resolved_height = float(physical_height) if physical_height is not None else height * scale
    return resolved_width, resolved_height


class FakePlatformBackend:
    """A fake platform with a manual clock and recorded wake-ups."""

    def __init__(self) -> None:
        self._now = 0.0
        self._events: list[Any] = []
        self._deadline: float | None = None
        self.deadline_requests: list[float | None] = []
        self.would_block_records: list[dict[str, Any]] = []
        self.would_block_count = 0
        self.lifecycle: list[str] = []
        self.wake_records: list[float] = []
        self.wake_count = 0
        self.logical_size: tuple[float, float] = (0.0, 0.0)
        self.physical_size: tuple[float, float] = (0.0, 0.0)
        self.scale = 1.0
        self.window_options: dict[str, Any] = {}

    @property
    def nearest_deadline(self) -> float | None:
        return self._deadline

    def set(self, seconds: float) -> None:
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            raise TypeError("clock time must be a number")

        value = float(seconds)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("clock time must be finite and non-negative")

        self._now = value

    def advance(self, seconds: float) -> None:
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            raise TypeError("clock delta must be a number")

        delta = float(seconds)
        if not math.isfinite(delta) or delta < 0.0:
            raise ValueError("clock delta must be finite and non-negative")

        self._now += delta

    def monotonic(self) -> float:
        return self._now

    def queue_event(self, event: Any) -> None:
        self._events.append(event)

    def queue_close(self) -> None:
        self.queue_event(CloseEvent())

    def _set_surface(
        self,
        *,
        logical_size: tuple[float, float] | None = None,
        scale: float | None = None,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> tuple[tuple[float, float], tuple[float, float]]:
        if logical_size is not None:
            self.logical_size = (float(logical_size[0]), float(logical_size[1]))
        if scale is not None:
            self.scale = float(scale)
        self.physical_size = _physical_extent(
            self.logical_size[0],
            self.logical_size[1],
            self.scale,
            physical_width,
            physical_height,
        )
        return self.logical_size, self.physical_size

    def resize(
        self,
        width: float,
        height: float,
        *,
        scale: float | None = None,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ResizeEvent:
        logical_size, physical_size = self._set_surface(
            logical_size=(width, height),
            scale=scale,
            physical_width=physical_width,
            physical_height=physical_height,
        )
        event = ResizeEvent(
            width=logical_size[0],
            height=logical_size[1],
            physical_width=physical_size[0],
            physical_height=physical_size[1],
            scale=self.scale,
        )
        self.queue_event(event)
        return event

    def set_scale(
        self,
        scale: float,
        *,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ScaleEvent:
        self.scale = float(scale)
        _, physical_size = self._set_surface(
            physical_width=physical_width,
            physical_height=physical_height,
        )
        event = ScaleEvent(
            scale=self.scale,
            physical_width=physical_size[0],
            physical_height=physical_size[1],
        )
        self.queue_event(event)
        return event

    def poll_events(self) -> tuple[Any, ...]:
        events = tuple(self._events)
        self._events.clear()
        return events

    def has_queued_events(self) -> bool:
        return bool(self._events)

    def schedule_deadline(self, deadline: float | None) -> None:
        if deadline is not None:
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
                raise TypeError("deadline must be a number or None")

            deadline = float(deadline)
            if not math.isfinite(deadline):
                raise ValueError("deadline must be finite")

        self._deadline = deadline
        self.deadline_requests.append(deadline)

    def wait_for_event(self, deadline: float | None = None) -> bool:
        """Return whether an event is waiting.

        If none is waiting, record that the call would have blocked.
        """
        if self._events:
            return True

        record = {
            "time": self._now,
            "deadline": deadline,
        }
        self.would_block_records.append(record)
        self.would_block_count += 1
        return False

    def wake(self) -> None:
        self.wake_count += 1
        self.wake_records.append(self._now)

    def create_window(
        self,
        title: str = "Quippy",
        width: int = 800,
        height: int = 600,
        resizable: bool = True,
        min_size: tuple[int, int] | None = None,
    ) -> None:
        self.window_options = {
            "title": title,
            "width": width,
            "height": height,
            "resizable": resizable,
            "min_size": min_size,
        }
        self.logical_size = (float(width), float(height))
        self.physical_size = (float(width) * self.scale, float(height) * self.scale)
        self.lifecycle.append("create")

    def show_window(self) -> None:
        self.lifecycle.append("show")

    def destroy_window(self) -> None:
        self.lifecycle.append("destroy")

    def surface_descriptor(self) -> str:
        return "fake-surface"


@dataclass(frozen=True, slots=True)
class FixedLineBox:
    """A deterministic line box produced by ``FixedTextMeasurer``."""

    text: str
    rect: Rect
    baseline: float


@dataclass(frozen=True, slots=True)
class FixedTextCall:
    """A recorded call to a ``FixedTextMeasurer`` measure or shape method."""

    text: str
    style: TextStyle
    paragraph: ParagraphOptions
    constraints: BoxConstraints
    direction: Direction


@dataclass(frozen=True, slots=True)
class FixedShapedParagraph:
    """A deterministic opaque shaped-paragraph handle for harness tests."""

    text: str
    size: Size
    lines: tuple[FixedLineBox, ...]
    align: str
    ellipsized: bool = False
    clipped: bool = False

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def line_box_height(self) -> float:
        return sum(line.rect.height for line in self.lines)


def _fixed_positive_metric(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")
    metric = float(value)
    if not math.isfinite(metric) or metric <= 0.0:
        raise ValueError(f"{name} must be finite and positive")
    return metric


def _fixed_align(text_align: TextAlign, direction: Direction) -> str:
    if text_align is TextAlign.CENTER:
        return "center"
    if direction is Direction.RTL:
        return "right" if text_align is TextAlign.START else "left"
    return "left" if text_align is TextAlign.START else "right"


_WHITESPACE_OR_WORD = re.compile(r"\s+|\S+")


class FixedTextMeasurer:
    """A deterministic fixed-metric text measurer for harness tests."""

    def __init__(self, *, char_width: float = 8.0, line_height: float = 16.0) -> None:
        self.char_width = _fixed_positive_metric(char_width, "char_width")
        self.line_height = _fixed_positive_metric(line_height, "line_height")
        self.measure_calls: list[FixedTextCall] = []
        self.shape_calls: list[FixedTextCall] = []

    def _wrap(self, text: str, wrap: bool, wrap_width: float | None) -> list[str]:
        lines: list[str] = []

        for hard_line in text.split("\n"):
            if not wrap or wrap_width is None:
                lines.append(hard_line)
                continue

            if hard_line == "":
                lines.append("")
                continue

            max_chars = math.floor(wrap_width / self.char_width + 1e-9)
            current = ""
            for match in _WHITESPACE_OR_WORD.finditer(hard_line):
                token = match.group(0)
                if token.isspace():
                    if current and len(current) + len(token) > max_chars:
                        stripped = current.rstrip()
                        lines.append(stripped if stripped else current)
                        current = ""
                    else:
                        current += token
                elif not current:
                    current = token
                elif len(current) + len(token) <= max_chars:
                    current += token
                else:
                    stripped = current.rstrip()
                    lines.append(stripped if stripped else current)
                    current = token
            lines.append(current)

        return lines

    def _apply_cap(
        self,
        lines: list[str],
        paragraph: ParagraphOptions,
        max_chars: int | None,
    ) -> tuple[list[str], bool, bool]:
        if paragraph.max_lines is None or len(lines) <= paragraph.max_lines:
            return lines, False, False

        capped = lines[: paragraph.max_lines]

        if paragraph.overflow is TextOverflow.CLIP:
            return capped, False, True

        last = capped[-1]
        if max_chars is not None:
            last = "…" if max_chars <= 0 else last[: max_chars - 1] + "…"
        else:
            last = last + "…"

        return [*capped[:-1], last], True, False

    def _wrapped_lines(
        self,
        text: str,
        paragraph: ParagraphOptions,
        wrap_width: float | None,
    ) -> tuple[list[str], bool, bool]:
        max_chars = (
            math.floor(wrap_width / self.char_width + 1e-9) if wrap_width is not None else None
        )
        lines = self._wrap(text, paragraph.wrap, wrap_width)
        return self._apply_cap(lines, paragraph, max_chars)

    def _layout(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> FixedShapedParagraph:
        if not isinstance(direction, Direction):
            raise TypeError("direction must be a Direction")
        wrap_width = (
            constraints.max_width
            if paragraph.wrap and math.isfinite(constraints.max_width)
            else None
        )
        lines, ellipsized, clipped = self._wrapped_lines(text, paragraph, wrap_width)
        natural_width = max((len(line) * self.char_width for line in lines), default=0.0)
        height = len(lines) * self.line_height
        settled = constraints.constrain(Size(natural_width, height))
        align = _fixed_align(paragraph.text_align, direction)
        boxes: list[FixedLineBox] = []

        for index, line in enumerate(lines):
            line_width = len(line) * self.char_width
            if align == "center":
                x = (settled.width - line_width) / 2.0
            elif align == "right":
                x = settled.width - line_width
            else:
                x = 0.0
            y = index * self.line_height
            boxes.append(
                FixedLineBox(
                    text=line,
                    rect=Rect(x, y, line_width, self.line_height),
                    baseline=y + self.line_height,
                )
            )

        return FixedShapedParagraph(
            text=text,
            size=settled,
            lines=tuple(boxes),
            align=align,
            ellipsized=ellipsized,
            clipped=clipped,
        )

    def _record(
        self,
        log: list[FixedTextCall],
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> None:
        log.append(
            FixedTextCall(
                text=text,
                style=style,
                paragraph=paragraph,
                constraints=constraints,
                direction=direction,
            )
        )

    def min_intrinsic_width(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        height: float,
        direction: Direction,
    ) -> float:
        if not paragraph.wrap:
            return self.max_intrinsic_width(text, style, paragraph, height, direction)

        lines = text.split("\n")
        lines, _, _ = self._apply_cap(lines, paragraph, None)
        longest = 0

        for line in lines:
            words = line.split()
            if not words and line:
                longest = max(longest, len(line))
            for word in words:
                longest = max(longest, len(word))

        return longest * self.char_width

    def max_intrinsic_width(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        height: float,
        direction: Direction,
    ) -> float:
        lines = text.split("\n")
        lines, _, _ = self._apply_cap(lines, paragraph, None)
        widest = max((len(line) for line in lines), default=0)
        return widest * self.char_width

    def _intrinsic_height(self, text: str, paragraph: ParagraphOptions, width: float) -> float:
        wrap_width: float | None = None
        if paragraph.wrap and math.isfinite(width):
            wrap_width = width
        lines, _, _ = self._wrapped_lines(text, paragraph, wrap_width)
        return len(lines) * self.line_height

    def min_intrinsic_height(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        width: float,
        direction: Direction,
    ) -> float:
        return self._intrinsic_height(text, paragraph, width)

    def max_intrinsic_height(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        width: float,
        direction: Direction,
    ) -> float:
        return self._intrinsic_height(text, paragraph, width)

    def measure(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> Size:
        self._record(self.measure_calls, text, style, paragraph, constraints, direction)
        return self._layout(text, style, paragraph, constraints, direction).size

    def shape(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> FixedShapedParagraph:
        self._record(self.shape_calls, text, style, paragraph, constraints, direction)
        return self._layout(text, style, paragraph, constraints, direction)


class RecordingRendererBackend:
    """A renderer fake that records display lists and lifecycle calls without a GPU."""

    def __init__(self) -> None:
        self.lifecycle: list[str] = []
        self._display_lists: list[tuple[Any, ...]] = []
        self.frame_count = 0
        self.present_count = 0
        self.close_count = 0
        self.create_args: dict[str, Any] | None = None
        self.resize_args: list[dict[str, Any]] = []

    @property
    def renderer_calls(self) -> int:
        return len(self.lifecycle)

    @property
    def display_lists(self) -> tuple[tuple[Any, ...], ...]:
        return tuple(self._display_lists)

    @property
    def last_display_list(self) -> tuple[Any, ...] | None:
        return self._display_lists[-1] if self._display_lists else None

    def create(
        self,
        descriptor: Any,
        *,
        width_px: int,
        height_px: int,
        scale: float,
        vsync: bool,
        background: Color,
    ) -> None:
        self.create_args = {
            "descriptor": descriptor,
            "width_px": width_px,
            "height_px": height_px,
            "scale": scale,
            "vsync": vsync,
            "background": background,
        }
        self.lifecycle.append("create")

    def resize(self, *, width_px: int, height_px: int, scale: float) -> None:
        self.resize_args.append({"width_px": width_px, "height_px": height_px, "scale": scale})
        self.lifecycle.append("resize")

    def render(self, display_list: tuple[Any, ...]) -> RenderOutcome:
        commands = tuple(display_list)
        self._display_lists.append(commands)
        self.frame_count += 1
        self.lifecycle.append("render")
        return RenderOutcome.DRAWN

    def present(self) -> PresentOutcome:
        self.present_count += 1
        self.lifecycle.append("present")
        return PresentOutcome.PRESENTED

    def close(self) -> None:
        self.close_count += 1
        self.lifecycle.append("close")
