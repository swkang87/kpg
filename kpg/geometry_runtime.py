"""실제 계산에 쓰인 라이브러리와 유효면의 비교용 기록."""
from hashlib import sha256
import platform


def versions():
    import numpy
    import scipy
    import shapely
    from scipy.spatial import _qhull

    return dict(python=platform.python_version(), numpy=numpy.__version__, scipy=scipy.__version__,
                shapely=shapely.__version__, geos=shapely.geos_version_string,
                qhull=getattr(_qhull, "__version__", "미확인"))


def faces_sha256(mesh):
    import numpy as np
    h = sha256()
    for array, kind in [(mesh.xyz, "<f8"), (mesh.triangles, "<i8"), (mesh.accepted, "?")]:
        h.update(str(array.shape).encode("ascii"))
        h.update(np.asarray(array, dtype=kind).tobytes())
    return h.hexdigest()
