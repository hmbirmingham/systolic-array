"""Reads one ARKitScenes scan straight from its zip files, without unpacking.

Data: Apple's ARKitScenes, https://github.com/apple/ARKitScenes, under its own licence.
Files go in explore/mesh/data/<scan>/, which git ignores.
"""
import io
import zipfile
from pathlib import Path

import numpy as np
from PIL import Image


class Scan:
    def __init__(self, scan="45261179"):
        self.scan = scan
        root = Path(__file__).parent / "data" / scan
        self.zips = {p.stem: zipfile.ZipFile(p) for p in root.glob("*.zip")}
        self.traj = np.loadtxt(root / "lowres_wide.traj")
        self.times = self._times("lowres_depth")
        self.ref_times = [t for t in self._times("highres_depth") if t in set(self.times)]

    def _times(self, name):
        return sorted(p[:-4].split("_")[-1] for p in self.zips[name].namelist() if p.endswith(".png"))

    def _png(self, name, t):
        return np.array(Image.open(io.BytesIO(self.zips[name].read(f"{name}/{self.scan}_{t}.png"))))

    def depth(self, t):
        """256x192 lidar depth in mm. 0 means no reading."""
        return self._png("lowres_depth", t)

    def confidence(self, t):
        """0 low, 1 medium, 2 high."""
        return self._png("confidence", t)

    def intrinsics(self, t):
        """fx, fy, cx, cy of the 256x192 image. File times can differ by 1 ms."""
        for ms in (0, 1, -1):
            name = f"lowres_wide_intrinsics/{self.scan}_{float(t) + ms / 1000:.3f}.pincam"
            if name in self.zips["lowres_wide_intrinsics"].NameToInfo:
                w, h, *k = map(float, self.zips["lowres_wide_intrinsics"].read(name).split())
                assert (w, h) == (256, 192)
                return k
        raise KeyError(t)

    def reference(self, t):
        """Laser scanner depth in mm, sampled at the lidar's pixel centres."""
        ref = self._png("highres_depth", t)
        h, w = ref.shape
        v = np.floor((np.arange(192) + .5) * h / 192).astype(int)
        u = np.floor((np.arange(256) + .5) * w / 256).astype(int)
        return ref[np.ix_(v, u)]

    def camera_to_world(self, t):
        """Nearest recorded pose and how old it is in seconds. World is z up.

        The file stores world to camera as an axis-angle rotation and a translation.
        """
        k = np.abs(self.traj[:, 0] - float(t)).argmin()
        a, tr = self.traj[k, 1:4], self.traj[k, 4:7]
        th = np.linalg.norm(a)
        x, y, z = a / th
        K = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
        R = np.eye(3) + np.sin(th) * K + (1 - np.cos(th)) * K @ K
        m = np.eye(4)
        m[:3, :3], m[:3, 3] = R.T, -R.T @ tr
        return m, abs(self.traj[k, 0] - float(t))
