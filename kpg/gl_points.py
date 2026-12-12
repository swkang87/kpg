"""Qt의 별도 OpenGL 화면에 점군만 그린다. 사용할 수 없으면 호출자가 CPU로 그린다."""
from contextlib import contextmanager

import numpy as np

try:
    from PySide6 import QtGui, QtOpenGL
except (ImportError, OSError):
    QtOpenGL = None


# QOpenGLFunctions는 OpenGL의 정수 상수를 받는다.
GL_POINTS = 0x0000
GL_DEPTH_BUFFER_BIT = 0x0100
GL_DEPTH_TEST = 0x0B71
GL_UNSIGNED_BYTE = 0x1401
GL_FLOAT = 0x1406
GL_RENDERER = 0x1F01
GL_COLOR_BUFFER_BIT = 0x4000
GL_PROGRAM_POINT_SIZE = 0x8642

VERTEX = """#version 330 core
layout(location = 0) in vec3 xyz;
layout(location = 1) in vec4 bgra;
uniform vec3 axisX, axisY, axisZ;
uniform vec2 center, viewport;
uniform float scale, depthFactor, pointSize;
out vec4 color;
void main() {
    vec2 pixel = roundEven(vec2(dot(xyz, axisX), dot(xyz, axisY)) * scale + center);
    vec2 position = (pixel + 0.5 * pointSize) / (viewport + pointSize) * 2.0 - 1.0;
    gl_Position = vec4(position.x, -position.y, -dot(xyz, axisZ) * depthFactor, 1.0);
    if (any(lessThan(pixel, vec2(0))) || any(greaterThanEqual(pixel, viewport)))
        gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
    gl_PointSize = pointSize;
    color = bgra.bgra;
}
"""

FRAGMENT = """#version 330 core
in vec4 color;
out vec4 result;
void main() { result = color; }
"""


class PointsRenderer:
    """GUI 스레드에서 사용한다. 좌표나 색을 바꾸면 새 배열을 전달한다."""

    def __init__(self):
        self.reason = self.renderer = ""
        self._context = self._surface = None
        self._program = self._vao = self._fbo = None
        self._buffers = []
        self._xyz = self._colors = None

    def _start(self):
        if QtOpenGL is None:
            raise RuntimeError("Qt OpenGL 모듈을 불러올 수 없습니다")
        app = QtGui.QGuiApplication.instance()
        if not isinstance(app, QtGui.QGuiApplication) or app.platformName() in ("offscreen", "minimal"):
            raise RuntimeError("현재 화면 환경에서는 OpenGL을 사용할 수 없습니다")
        fmt = QtGui.QSurfaceFormat()
        fmt.setRenderableType(QtGui.QSurfaceFormat.RenderableType.OpenGL)
        fmt.setVersion(3, 3)
        fmt.setProfile(QtGui.QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        ctx = QtGui.QOpenGLContext()
        ctx.setFormat(fmt)
        if not ctx.create() or ctx.isOpenGLES() or ctx.format().version() < (3, 3):
            raise RuntimeError("OpenGL 3.3 이상이 필요합니다")
        surface = QtGui.QOffscreenSurface()
        surface.setFormat(ctx.format())
        surface.create()
        if not surface.isValid():
            raise RuntimeError("OpenGL 작업 화면을 만들 수 없습니다")
        self._context, self._surface = ctx, surface

    @contextmanager
    def _current(self, *, closing=False):
        previous = QtGui.QOpenGLContext.currentContext()
        surface = previous.surface() if previous else None
        active = self._context.makeCurrent(self._surface)
        if not active and not closing:
            raise RuntimeError("OpenGL 컨텍스트를 활성화하지 못했습니다")
        try:
            yield self._context.functions() if active else None
        finally:
            if active:
                self._context.doneCurrent()
            if active and surface is not None:
                previous.makeCurrent(surface)

    def _initialize(self, gl):
        self.renderer = gl.glGetString(GL_RENDERER)
        self._program = program = QtOpenGL.QOpenGLShaderProgram()
        shader = QtOpenGL.QOpenGLShader.ShaderTypeBit
        for kind, source in ((shader.Vertex, VERTEX), (shader.Fragment, FRAGMENT)):
            if not program.addShaderFromSourceCode(kind, source):
                raise RuntimeError(program.log())
        if not program.link() or not program.bind():
            raise RuntimeError(program.log())
        self._vao = QtOpenGL.QOpenGLVertexArrayObject()
        if not self._vao.create():
            raise RuntimeError("점군 정점 배열을 만들 수 없습니다")
        self._vao.bind()
        for index, (kind, size) in enumerate(((GL_FLOAT, 3), (GL_UNSIGNED_BYTE, 4))):
            buffer = QtOpenGL.QOpenGLBuffer()
            if not buffer.create() or not buffer.bind():
                raise RuntimeError("점군 버퍼를 만들 수 없습니다")
            self._buffers.append(buffer)
            program.enableAttributeArray(index)
            program.setAttributeBuffer(index, kind, 0, size)
        gl.glEnable(GL_PROGRAM_POINT_SIZE)
        gl.glEnable(GL_DEPTH_TEST)
        gl.glClearColor(0, 0, 0, 0)

    def _upload(self, index, data):
        buffer = self._buffers[index]
        if not buffer.bind():
            raise RuntimeError("점군 버퍼에 연결할 수 없습니다")
        buffer.allocate(data.tobytes(), data.nbytes)
        if buffer.size() != data.nbytes:
            raise RuntimeError("점군을 위한 그래픽 메모리가 부족합니다")

    def _update_buffers(self, xyz, colors):
        if xyz.shape != (len(xyz), 3) or colors.shape != (len(xyz),):
            raise ValueError("점군의 점 수와 색상 배열을 확인하세요")
        if self._xyz is not xyz:
            positions = np.asarray(xyz, dtype=np.float32)
            self._upload(0, positions)
            # 중심에서 가장 먼 점도 모든 회전에서 깊이 절단면 안에 둔다.
            extent = max(abs(float(positions.min())), abs(float(positions.max())), 1e-6)
            self._depth_factor = 0.5 / extent
            self._xyz = xyz
        if self._colors is not colors:
            self._upload(1, np.asarray(colors, dtype="<u4"))
            self._colors = colors

    def _draw(self, gl, xyz, colors, axes, center, scale, width, height, point_size):
        if self._program is None:
            self._initialize(gl)
        self._update_buffers(xyz, colors)
        if self._fbo is None or (self._fbo.width(), self._fbo.height()) != (width, height):
            fbo = QtOpenGL.QOpenGLFramebufferObject
            self._fbo = fbo(width, height, fbo.Attachment.Depth)
        if (not self._fbo.isValid() or not self._fbo.bind()
                or self._fbo.attachment() == QtOpenGL.QOpenGLFramebufferObject.Attachment.NoAttachment):
            raise RuntimeError("점군 화면 버퍼를 만들 수 없습니다")
        # 오른쪽·아래쪽 가장자리의 점은 중심이 프레임 밖에 있어도 일부가 보여야 한다.
        gl.glViewport(0, -point_size, width + point_size, height + point_size)
        gl.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        location = self._program.uniformLocation
        for name, axis in zip(("axisX", "axisY", "axisZ"), axes):
            gl.glUniform3f(location(name), *axis)
        gl.glUniform2f(location("center"), center.x(), center.y())
        gl.glUniform2f(location("viewport"), width, height)
        gl.glUniform1f(location("scale"), scale)
        gl.glUniform1f(location("pointSize"), point_size)
        gl.glUniform1f(location("depthFactor"), self._depth_factor)
        gl.glDrawArrays(GL_POINTS, 0, len(xyz))
        image = self._fbo.toImage()
        error = gl.glGetError()
        if error or image.isNull():
            raise RuntimeError(f"OpenGL 점군 그리기 오류 ({error:#x})")
        return image

    def render(self, xyz, colors, axes, center, scale, width, height, point_size=2):
        """투명 배경의 QImage를 돌려준다. 같은 배열로 시점만 바꾸면 재전송하지 않는다."""
        if self.reason or width < 1 or height < 1 or not len(xyz):
            return None
        if type(point_size) is not int or not 1 <= point_size <= 5:
            return None
        try:
            if self._context is None:
                self._start()
            with self._current() as gl:
                return self._draw(gl, xyz, colors, axes, center, scale, width, height, point_size)
        except Exception as exc:
            # 실패한 드라이버에서 매번 다시 초기화하지 않는다.
            self.reason = str(exc) or type(exc).__name__
            self.close()
            return None

    def close(self):
        self._xyz = self._colors = None
        if self._context is not None:
            # 드라이버가 컨텍스트를 잃었더라도 Qt 객체와 버퍼 참조를 비운다.
            with self._current(closing=True):
                self._buffers.clear()
                self._fbo = self._vao = self._program = None
            self._surface.destroy()
            self._context = self._surface = None
