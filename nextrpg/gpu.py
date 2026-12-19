"""Small GPU layer on top of pyglet's OpenGL bindings.

Everything the engine draws goes through a texture-backed :class:`Surface`
(render-to-texture via a framebuffer object) and a handful of GLSL shaders:
textured quads, signed-distance rounded rectangles/circles, flat triangles and
a separable Gaussian blur. It runs on pyglet/OpenGL directly; no SDL layer.
"""

from __future__ import annotations

import ctypes
import math
from collections.abc import Sequence
from math import ceil
from typing import Any, NamedTuple

import pyglet

pyglet.options["shadow_window"] = False

from pyglet.gl import (
    GL_ARRAY_BUFFER,
    GL_BLEND,
    GL_CLAMP_TO_EDGE,
    GL_COLOR_ATTACHMENT0,
    GL_COLOR_BUFFER_BIT,
    GL_DEPTH_TEST,
    GL_FALSE,
    GL_FLOAT,
    GL_FRAMEBUFFER,
    GL_FRAMEBUFFER_COMPLETE,
    GL_LINEAR,
    GL_ONE,
    GL_ONE_MINUS_SRC_ALPHA,
    GL_RGBA,
    GL_RGBA8,
    GL_SCISSOR_TEST,
    GL_STREAM_DRAW,
    GL_TEXTURE_2D,
    GL_TEXTURE_MAG_FILTER,
    GL_TEXTURE_MIN_FILTER,
    GL_TEXTURE_WRAP_S,
    GL_TEXTURE_WRAP_T,
    GL_TRIANGLES,
    GL_UNSIGNED_BYTE,
    GLsizeiptr,
    GLuint,
    glActiveTexture,
    glBindBuffer,
    glBindFramebuffer,
    glBindTexture,
    glBindVertexArray,
    glBlendFuncSeparate,
    glBufferData,
    glCheckFramebufferStatus,
    glClear,
    glClearColor,
    glDisable,
    glDisableVertexAttribArray,
    glDrawArrays,
    glEnable,
    glEnableVertexAttribArray,
    glFramebufferTexture2D,
    glGenBuffers,
    glGenFramebuffers,
    glGenTextures,
    glGenVertexArrays,
    glReadBuffer,
    glReadPixels,
    glScissor,
    glTexImage2D,
    glTexParameteri,
    glTexSubImage2D,
    glVertexAttribPointer,
    glViewport,
)
from pyglet.graphics.shader import Shader, ShaderProgram

from nextrpg.geometry import Size


class Pixel(NamedTuple):
    r: int
    g: int
    b: int
    a: int = 255


_HOLDER: Any = None


def _try_current_context() -> Any:
    import pyglet.gl as pgl

    return getattr(pgl, "current_context", None)


def ensure_context() -> Any:
    """Return the active OpenGL context, creating a hidden one if needed."""
    global _HOLDER
    ctx = _try_current_context()
    if ctx is not None:
        return ctx
    if _HOLDER is None:
        import pyglet.window

        _HOLDER = pyglet.window.Window(
            width=1, height=1, visible=False, caption="nextrpg offscreen"
        )
    else:
        _HOLDER.switch_to()
    return _try_current_context()


# ---------------------------------------------------------------------------
# Shaders
# ---------------------------------------------------------------------------

_SPRITE_VS = """#version 330 core
layout(location=0) in vec2 a_pos;
layout(location=1) in vec2 a_uv;
layout(location=2) in vec4 a_col;
uniform vec2 u_target;
out vec2 v_uv;
out vec4 v_col;
void main() {
    gl_Position = vec4(a_pos / u_target * 2.0 - 1.0, 0.0, 1.0);
    v_uv = a_uv;
    v_col = a_col;
}
"""

_SPRITE_FS = """#version 330 core
in vec2 v_uv;
in vec4 v_col;
out vec4 o;
uniform sampler2D u_tex;
uniform int u_textured;
void main() {
    vec4 c = u_textured == 1 ? texture(u_tex, v_uv) : vec4(1.0);
    float a = c.a * v_col.a;
    o = vec4(c.rgb * v_col.rgb * v_col.a, a);
}
"""

_SHAPE_VS = """#version 330 core
layout(location=0) in vec2 a_pos;
uniform vec2 u_target;
out vec2 v_px;
void main() {
    gl_Position = vec4(a_pos / u_target * 2.0 - 1.0, 0.0, 1.0);
    v_px = a_pos;
}
"""

_SHAPE_FS = """#version 330 core
in vec2 v_px;
out vec4 o;
uniform vec2 u_center;
uniform vec2 u_half;
uniform float u_radius;
uniform float u_ring;
uniform float u_circle;
uniform vec4 u_color;
void main() {
    float dist;
    if (u_circle > 0.5) {
        dist = length(v_px - u_center) - u_half.x;
    } else {
        vec2 d = abs(v_px - u_center) - u_half + vec2(u_radius);
        dist = length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - u_radius;
    }
    float outer = clamp(0.5 - dist, 0.0, 1.0);
    float inner = u_ring > 0.0 ? clamp(0.5 - (dist + u_ring), 0.0, 1.0) : 0.0;
    float cov = outer - inner;
    float a = u_color.a * cov;
    o = vec4(u_color.rgb * a, a);
}
"""

_BLUR_VS = """#version 330 core
layout(location=0) in vec2 a_pos;
out vec2 v_uv;
void main() {
    gl_Position = vec4(a_pos, 0.0, 1.0);
    v_uv = a_pos * 0.5 + 0.5;
}
"""

_MAX_TAPS = 48

_BLUR_FS = (
    """#version 330 core
in vec2 v_uv;
out vec4 o;
uniform sampler2D u_tex;
uniform vec2 u_step;
uniform int u_taps;
uniform float u_weights["""
    + str(_MAX_TAPS + 1)
    + """];
void main() {
    vec4 sum = texture(u_tex, v_uv) * u_weights[0];
    for (int i = 1; i <= """
    + str(_MAX_TAPS)
    + """; i++) {
        if (i > u_taps) break;
        vec2 off = u_step * float(i);
        sum += (texture(u_tex, v_uv + off) + texture(u_tex, v_uv - off)) * u_weights[i];
    }
    o = sum;
}
"""
)


class _Resources:
    """GL objects belonging to one context (programs/VAOs are not shared)."""

    def __init__(self) -> None:
        self.sprite = ShaderProgram(
            Shader(_SPRITE_VS, "vertex"), Shader(_SPRITE_FS, "fragment")
        )
        self.shape = ShaderProgram(
            Shader(_SHAPE_VS, "vertex"), Shader(_SHAPE_FS, "fragment")
        )
        self.blur = ShaderProgram(
            Shader(_BLUR_VS, "vertex"), Shader(_BLUR_FS, "fragment")
        )
        self.sprite_vao, self.sprite_vbo = _make_vao()
        self.shape_vao, self.shape_vbo = _make_vao()
        self.blur_vao, self.blur_vbo = _make_vao()
        self.white = _new_texture(1, 1, bytes((255, 255, 255, 255)))


def _make_vao() -> tuple[Any, Any]:
    vao = GLuint()
    glGenVertexArrays(1, ctypes.byref(vao))
    vbo = GLuint()
    glGenBuffers(1, ctypes.byref(vbo))
    return vao, vbo


_RESOURCES: dict[int, _Resources] = {}
_CONTEXT_GENERATION = 0


def _resources() -> _Resources:
    ctx = ensure_context()
    key = id(ctx)
    res = _RESOURCES.get(key)
    if res is None:
        res = _Resources()
        _RESOURCES[key] = res
    return res


def clear_context_caches() -> None:
    """Forget per-context shader/program objects (e.g. after closing a window)."""
    global _CONTEXT_GENERATION
    _CONTEXT_GENERATION += 1
    _RESOURCES.clear()


# ---------------------------------------------------------------------------
# Textures and surfaces
# ---------------------------------------------------------------------------


def _new_texture(width: int, height: int, data: bytes | None) -> int:
    tex = GLuint()
    glGenTextures(1, ctypes.byref(tex))
    tex_id = int(tex.value)
    glBindTexture(GL_TEXTURE_2D, tex_id)
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
    if data is None:
        data = bytes(width * height * 4)
    arr = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    glTexImage2D(
        GL_TEXTURE_2D,
        0,
        GL_RGBA8,
        width,
        height,
        0,
        GL_RGBA,
        GL_UNSIGNED_BYTE,
        ctypes.cast(arr, ctypes.c_void_p),
    )
    return tex_id


def _upload_texture(tex_id: int, width: int, height: int, data: bytes) -> None:
    glBindTexture(GL_TEXTURE_2D, tex_id)
    arr = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    glTexSubImage2D(
        GL_TEXTURE_2D,
        0,
        0,
        0,
        width,
        height,
        GL_RGBA,
        GL_UNSIGNED_BYTE,
        ctypes.cast(arr, ctypes.c_void_p),
    )


def _premultiply(data: bytes) -> bytes:
    out = bytearray(data)
    for i in range(0, len(out), 4):
        a = out[i + 3]
        if a == 0:
            out[i] = out[i + 1] = out[i + 2] = 0
        elif a != 255:
            out[i] = (out[i] * a + 127) // 255
            out[i + 1] = (out[i + 1] * a + 127) // 255
            out[i + 2] = (out[i + 2] * a + 127) // 255
    return bytes(out)


def _unpremultiply(data: bytes) -> bytes:
    out = bytearray(data)
    for i in range(0, len(out), 4):
        a = out[i + 3]
        if a == 0:
            out[i] = out[i + 1] = out[i + 2] = 0
        elif a != 255:
            out[i] = min(255, (out[i] * 255 + a // 2) // a)
            out[i + 1] = min(255, (out[i + 1] * 255 + a // 2) // a)
            out[i + 2] = min(255, (out[i + 2] * 255 + a // 2) // a)
    return bytes(out)


def _flip_rows(data: bytes, width: int, height: int) -> bytes:
    stride = width * 4
    rows = [data[y * stride : (y + 1) * stride] for y in range(height)]
    rows.reverse()
    return b"".join(rows)


class Surface:
    """An RGBA8 texture that can be drawn to (via an FBO) and read back."""

    def __init__(
        self,
        size: tuple[int, int] | Size,
        *,
        pixels: bytes | None = None,
        top_down: bool = True,
    ) -> None:
        if isinstance(size, Size):
            width, height = round(size.width), round(size.height)
        else:
            width, height = int(size[0]), int(size[1])
        width, height = max(1, width), max(1, height)
        ensure_context()
        if pixels is not None:
            pixels = _premultiply(pixels)
            if top_down:
                pixels = _flip_rows(pixels, width, height)
        self.width = width
        self.height = height
        self.texture = _new_texture(width, height, pixels)
        self._fbos: dict[int, Any] = {}
        self._fbo_generation = _CONTEXT_GENERATION
        self._alpha = 255
        self._pixels: bytes | None = None

    # -- basic queries --------------------------------------------------
    def get_size(self) -> tuple[int, int]:
        return (self.width, self.height)

    def get_width(self) -> int:
        return self.width

    def get_height(self) -> int:
        return self.height

    def get_rect(self) -> Any:
        from nextrpg.geometry import Rect

        return Rect(0, 0, self.width, self.height)

    @property
    def alpha(self) -> int:
        return self._alpha

    def get_alpha(self) -> int | None:
        return None if self._alpha == 255 else self._alpha

    def set_alpha(self, value: int | None) -> None:
        self._alpha = 255 if value is None else max(0, min(255, int(value)))

    # -- pixel data -----------------------------------------------------
    def invalidate(self) -> None:
        self._pixels = None

    def to_pil(self) -> Any:
        from PIL import Image

        return Image.frombuffer(
            "RGBA", (self.width, self.height), self.pixels(), "raw", "RGBA", 0, 1
        ).copy()

    def pixels(self) -> bytes:
        """Top-down RGBA bytes (cached until the surface is drawn to again)."""
        if self._pixels is None:
            fbo = self._fbo()
            ensure_context()
            res = _resources()
            glBindFramebuffer(GL_FRAMEBUFFER, fbo)
            glReadBuffer(GL_COLOR_ATTACHMENT0)
            glPixelStorei_alignment()
            out = (ctypes.c_ubyte * (self.width * self.height * 4))()
            glReadPixels(
                0, 0, self.width, self.height, GL_RGBA, GL_UNSIGNED_BYTE, out
            )
            glBindFramebuffer(GL_FRAMEBUFFER, 0)
            self._pixels = _unpremultiply(
                _flip_rows(bytes(out), self.width, self.height)
            )
            del res
        return self._pixels

    def get_at(self, pos: tuple[int, int]) -> Pixel:
        x, y = int(pos[0]), int(pos[1])
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise IndexError(f"Position {(x, y)} outside surface {self.width}x{self.height}.")
        data = self.pixels()
        index = (y * self.width + x) * 4
        return Pixel(data[index], data[index + 1], data[index + 2], data[index + 3])

    def save(self, path: Any) -> None:
        self.to_pil().save(str(path))

    def fill(self, color: tuple[int, ...], rect: Any = None) -> None:
        """Fill the whole surface (replacing pixels) or a rect (alpha-blended)."""
        rgba = (
            int(color[0]),
            int(color[1]),
            int(color[2]),
            int(color[3]) if len(color) > 3 else 255,
        )
        if rect is None:
            clear(self, rgba)
            return
        from nextrpg.color import Color
        from nextrpg.drawing import Canvas

        Canvas(self).rect(rect, Color(*rgba))

    def copy(self) -> Surface:
        result = Surface((self.width, self.height))
        blit_texture(result, self.texture, (0, 0, self.width, self.height), (0, 0, self.width, self.height), (self.width, self.height))
        result._alpha = self._alpha
        return result

    # -- target ---------------------------------------------------------
    def _fbo(self) -> Any:
        ctx = ensure_context()
        if self._fbo_generation != _CONTEXT_GENERATION:
            self._fbos.clear()
            self._fbo_generation = _CONTEXT_GENERATION
        key = id(ctx)
        fbo = self._fbos.get(key)
        if fbo is None:
            fbo = GLuint()
            glGenFramebuffers(1, ctypes.byref(fbo))
            glBindFramebuffer(GL_FRAMEBUFFER, fbo)
            glFramebufferTexture2D(
                GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, self.texture, 0
            )
            status = glCheckFramebufferStatus(GL_FRAMEBUFFER)
            glBindFramebuffer(GL_FRAMEBUFFER, 0)
            if status != GL_FRAMEBUFFER_COMPLETE:
                raise RuntimeError(f"Incomplete framebuffer (status {status}).")
            self._fbos[key] = fbo
        return fbo

    def bind(self) -> None:
        glBindFramebuffer(GL_FRAMEBUFFER, self._fbo())
        glViewport(0, 0, self.width, self.height)
        self.invalidate()

    def __repr__(self) -> str:
        return f"Surface({self.width}x{self.height})"


def glPixelStorei_alignment() -> None:
    from pyglet.gl import glPixelStorei

    glPixelStorei(0x0CF5, 1)  # GL_UNPACK_ALIGNMENT / GL_PACK_ALIGNMENT = 1


def surface_from_pil(image: Any) -> Surface:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    return Surface(image.size, pixels=image.tobytes())


def load_surface(path: Any) -> Surface:
    from PIL import Image

    with Image.open(path) as image:
        return surface_from_pil(image)


def save_surface(surface: Surface, path: Any) -> None:
    surface.save(path)


# ---------------------------------------------------------------------------
# Draw calls
# ---------------------------------------------------------------------------


def _bind_target(target: Surface | None, width: int, height: int) -> None:
    if target is None:
        glBindFramebuffer(GL_FRAMEBUFFER, 0)
    else:
        glBindFramebuffer(GL_FRAMEBUFFER, target._fbo())
        target.invalidate()
    glViewport(0, 0, width, height)
    glDisable(GL_DEPTH_TEST)


def _upload_vertices(res: _Resources, vao: Any, vbo: Any, values: list[float]) -> int:
    data = (ctypes.c_float * len(values))(*values)
    glBindVertexArray(vao)
    glBindBuffer(GL_ARRAY_BUFFER, vbo)
    glBufferData(
        GL_ARRAY_BUFFER,
        GLsizeiptr(ctypes.sizeof(data)),
        ctypes.cast(data, ctypes.c_void_p),
        GL_STREAM_DRAW,
    )
    stride = 8 * 4
    glEnableVertexAttribArray(0)
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, stride, ctypes.c_void_p(0))
    glEnableVertexAttribArray(1)
    glVertexAttribPointer(1, 2, GL_FLOAT, GL_FALSE, stride, ctypes.c_void_p(8))
    glEnableVertexAttribArray(2)
    glVertexAttribPointer(2, 4, GL_FLOAT, GL_FALSE, stride, ctypes.c_void_p(16))
    del res
    return len(values) // 8


def _prepare_blend() -> None:
    glEnable(GL_BLEND)
    glBlendFuncSeparate(GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA)


def blit_texture(
    target: Surface,
    texture: int,
    dst: tuple[float, float, float, float],
    src: tuple[float, float, float, float],
    src_size: tuple[int, int],
    *,
    alpha: float = 1.0,
    tint: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0),
    flip_h: bool = False,
    flip_v: bool = False,
) -> None:
    """Draw ``texture`` (region ``src``) into ``target`` at pixel rect ``dst``.

    ``dst`` and ``src`` are top-left based pixel rectangles.
    """
    dx, dy, dw, dh = dst
    if dw <= 0 or dh <= 0 or alpha <= 0:
        return
    sw, sh = src_size
    sx, sy, rw, rh = src
    if rw <= 0 or rh <= 0:
        return
    u0, u1 = sx / sw, (sx + rw) / sw
    # Texture memory is already flipped on upload/readback: v=1 is the top.
    v_top, v_bottom = 1.0 - sy / sh, 1.0 - (sy + rh) / sh
    if flip_h:
        u0, u1 = u1, u0
    if flip_v:
        v_top, v_bottom = v_bottom, v_top

    tw, th = target.width, target.height
    x0, x1 = dx, dx + dw
    # GL y-up coordinates: top edge has larger y.
    yt, yb = th - dy, th - (dy + dh)
    r, g, b, a = tint[0], tint[1], tint[2], tint[3] * alpha
    verts = [
        x0, yt, u0, v_top, r, g, b, a,
        x1, yt, u1, v_top, r, g, b, a,
        x1, yb, u1, v_bottom, r, g, b, a,
        x0, yt, u0, v_top, r, g, b, a,
        x1, yb, u1, v_bottom, r, g, b, a,
        x0, yb, u0, v_bottom, r, g, b, a,
    ]
    res = _resources()
    _bind_target(target, tw, th)
    _prepare_blend()
    res.sprite.use()
    res.sprite["u_target"] = (float(tw), float(th))
    res.sprite["u_textured"] = 1
    res.sprite["u_tex"] = 0
    glActiveTexture(0x84C0)  # GL_TEXTURE0
    glBindTexture(GL_TEXTURE_2D, texture)
    count = _upload_vertices(res, res.sprite_vao, res.sprite_vbo, verts)
    glDrawArrays(GL_TRIANGLES, 0, count)


def blit_surface(
    target: Surface,
    source: Surface,
    dst: tuple[float, float, float, float],
    src: tuple[float, float, float, float] | None = None,
    *,
    alpha: float = 1.0,
) -> None:
    if src is None:
        src = (0.0, 0.0, float(source.width), float(source.height))
    effective = alpha * (source._alpha / 255.0)
    blit_texture(
        target,
        source.texture,
        dst,
        src,
        (source.width, source.height),
        alpha=effective,
    )


def _shape_quad(target: Surface, x: float, y: float, w: float, h: float) -> list[float]:
    th = target.height
    pad = 2.0
    x0, x1 = x - pad, x + w + pad
    yt, yb = th - (y - pad), th - (y + h + pad)
    return [
        x0, yt, x0, yb, x1, yb,
        x0, yt, x1, yb, x1, yt,
    ]


def _draw_shape(
    target: Surface,
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    circle: bool,
    radius: float,
    ring: float,
    color: tuple[float, float, float, float],
) -> None:
    if w <= 0 or h <= 0 or color[3] <= 0:
        return
    tw, th = target.width, target.height
    res = _resources()
    _bind_target(target, tw, th)
    _prepare_blend()
    res.shape.use()
    res.shape["u_target"] = (float(tw), float(th))
    if circle:
        cx, cy = x + w / 2.0, th - (y + h / 2.0)
        res.shape["u_center"] = (cx, cy)
        res.shape["u_half"] = (w / 2.0, h / 2.0)
        res.shape["u_circle"] = 1.0
        res.shape["u_radius"] = 0.0
    else:
        cx, cy = x + w / 2.0, th - (y + h / 2.0)
        res.shape["u_center"] = (cx, cy)
        res.shape["u_half"] = (w / 2.0, h / 2.0)
        res.shape["u_circle"] = 0.0
        res.shape["u_radius"] = float(max(0.0, min(radius, w / 2.0, h / 2.0)))
    res.shape["u_ring"] = float(ring)
    res.shape["u_color"] = (color[0], color[1], color[2], color[3])
    verts = _shape_quad(target, x, y, w, h)
    glBindVertexArray(res.shape_vao)
    glBindBuffer(GL_ARRAY_BUFFER, res.shape_vbo)
    data = (ctypes.c_float * len(verts))(*verts)
    glBufferData(
        GL_ARRAY_BUFFER,
        GLsizeiptr(ctypes.sizeof(data)),
        ctypes.cast(data, ctypes.c_void_p),
        GL_STREAM_DRAW,
    )
    glEnableVertexAttribArray(0)
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 8, ctypes.c_void_p(0))
    glDisableVertexAttribArray(1)
    glDisableVertexAttribArray(2)
    glDrawArrays(GL_TRIANGLES, 0, 6)


def draw_rounded_rect(
    target: Surface,
    x: float,
    y: float,
    w: float,
    h: float,
    radius: float,
    ring: float,
    color: tuple[float, float, float, float],
) -> None:
    _draw_shape(
        target, x, y, w, h, circle=False, radius=radius, ring=ring, color=color
    )


def draw_circle(
    target: Surface,
    cx: float,
    cy: float,
    radius: float,
    ring: float,
    color: tuple[float, float, float, float],
) -> None:
    diameter = radius * 2.0
    _draw_shape(
        target,
        cx - radius,
        cy - radius,
        diameter,
        diameter,
        circle=True,
        radius=radius,
        ring=ring,
        color=color,
    )


def draw_triangles(
    target: Surface,
    triangles: Sequence[Sequence[float]],
) -> None:
    """Draw triangles given as 18 floats: ``x, y, r, g, b, a`` per vertex."""
    if not triangles:
        return
    th = target.height
    verts: list[float] = []
    for tri in triangles:
        for i in range(0, 18, 6):
            x, y, r, g, b, a = tri[i : i + 6]
            verts.extend((x, th - y, 0.0, 0.0, r, g, b, a))
    res = _resources()
    _bind_target(target, target.width, th)
    _prepare_blend()
    res.sprite.use()
    res.sprite["u_target"] = (float(target.width), float(th))
    res.sprite["u_textured"] = 0
    res.sprite["u_tex"] = 0
    glActiveTexture(0x84C0)
    glBindTexture(GL_TEXTURE_2D, res.white)
    count = _upload_vertices(res, res.sprite_vao, res.sprite_vbo, verts)
    glDrawArrays(GL_TRIANGLES, 0, count)


def clear(target: Surface, color: tuple[int, int, int, int]) -> None:
    tw, th = target.width, target.height
    res = _resources()
    _bind_target(target, tw, th)
    glDisable(GL_SCISSOR_TEST)
    glClearColor(color[0] / 255.0, color[1] / 255.0, color[2] / 255.0, color[3] / 255.0)
    glClear(GL_COLOR_BUFFER_BIT)
    del res


def set_scissor(target: Surface, rect: tuple[float, float, float, float] | None) -> None:
    res = _resources()
    tw, th = target.width, target.height
    _bind_target(target, tw, th)
    if rect is None:
        glDisable(GL_SCISSOR_TEST)
        return
    x, y, w, h = rect
    glEnable(GL_SCISSOR_TEST)
    glScissor(
        round(x),
        round(th - (y + h)),
        max(0, round(w)),
        max(0, round(h)),
    )
    del res


def reset_scissor() -> None:
    glDisable(GL_SCISSOR_TEST)


# ---------------------------------------------------------------------------
# Gaussian blur (separable two-pass shader)
# ---------------------------------------------------------------------------


def blur_surface(surface: Surface, radius: float = 10.0) -> Surface:
    """Gaussian blur of ``surface`` with ``radius`` (in pixels).

    Runs two separable shader passes (horizontal, vertical) on the GPU using a
    normalized Gaussian kernel with up to 48 taps per side.
    """
    if radius <= 0 or surface.width <= 1 or surface.height <= 1:
        return surface
    sigma = max(0.5, radius / 2.0)
    taps = min(_MAX_TAPS, max(1, ceil(sigma * 2.5)))
    raw = [math.exp(-0.5 * (i / sigma) ** 2) for i in range(taps + 1)]
    center = raw[0]
    total = center + 2.0 * sum(raw[1:])
    weights = [w / total for w in raw] + [0.0] * (_MAX_TAPS - taps)
    result = Surface((surface.width, surface.height))
    temp = Surface((surface.width, surface.height))
    _blur_pass(surface, temp, weights, taps, (1.0 / surface.width, 0.0))
    _blur_pass(temp, result, weights, taps, (0.0, 1.0 / surface.height))
    return result


def _blur_pass(
    source: Surface,
    target: Surface,
    weights: list[float],
    taps: int,
    step: tuple[float, float],
) -> None:
    res = _resources()
    tw, th = target.width, target.height
    _bind_target(target, tw, th)
    glDisable(GL_BLEND)
    glDisable(GL_SCISSOR_TEST)
    res.blur.use()
    res.blur["u_tex"] = 0
    res.blur["u_step"] = step
    res.blur["u_taps"] = taps
    res.blur["u_weights"] = weights
    glActiveTexture(0x84C0)
    glBindTexture(GL_TEXTURE_2D, source.texture)
    quad = (-1.0, -1.0, 1.0, -1.0, 1.0, 1.0, -1.0, -1.0, 1.0, 1.0, -1.0, 1.0)
    glBindVertexArray(res.blur_vao)
    glBindBuffer(GL_ARRAY_BUFFER, res.blur_vbo)
    data = (ctypes.c_float * len(quad))(*quad)
    glBufferData(
        GL_ARRAY_BUFFER,
        GLsizeiptr(ctypes.sizeof(data)),
        ctypes.cast(data, ctypes.c_void_p),
        GL_STREAM_DRAW,
    )
    glEnableVertexAttribArray(0)
    glVertexAttribPointer(0, 2, GL_FLOAT, GL_FALSE, 8, ctypes.c_void_p(0))
    glDisableVertexAttribArray(1)
    glDisableVertexAttribArray(2)
    glDrawArrays(GL_TRIANGLES, 0, 6)


def present(
    texture: int,
    tex_size: tuple[int, int],
    dst: tuple[float, float, float, float],
    window_size: tuple[int, int],
    background: tuple[int, int, int, int],
) -> None:
    """Blit ``texture`` into the default framebuffer (GL y-up ``dst``)."""
    ww, wh = window_size
    glBindFramebuffer(GL_FRAMEBUFFER, 0)
    glViewport(0, 0, ww, wh)
    glDisable(GL_SCISSOR_TEST)
    glClearColor(
        background[0] / 255.0,
        background[1] / 255.0,
        background[2] / 255.0,
        background[3] / 255.0,
    )
    glClear(GL_COLOR_BUFFER_BIT)
    glDisable(GL_DEPTH_TEST)
    glEnable(GL_BLEND)
    glBlendFuncSeparate(GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_ONE, GL_ONE_MINUS_SRC_ALPHA)
    x0, y0, x1, y1 = dst
    verts = [
        x0, y0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0,
        x1, y0, 1.0, 0.0, 1.0, 1.0, 1.0, 1.0,
        x1, y1, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0,
        x0, y0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0,
        x1, y1, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0,
        x0, y1, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0,
    ]
    res = _resources()
    res.sprite.use()
    res.sprite["u_target"] = (float(ww), float(wh))
    res.sprite["u_textured"] = 1
    res.sprite["u_tex"] = 0
    glActiveTexture(0x84C0)
    glBindTexture(GL_TEXTURE_2D, texture)
    count = _upload_vertices(res, res.sprite_vao, res.sprite_vbo, verts)
    glDrawArrays(GL_TRIANGLES, 0, count)