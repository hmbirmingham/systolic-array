"""Which readings to send, in whole numbers: the reference for doing it on the FPGA.

The same rule as explore/mesh/lidar_moves.py, with what a chip would rather not do taken
out. The room is 2 cm cubes, one 16-bit word each:

    count (2)   frames this cube has been sent in, up to KEEP
    away  (3)   frames I looked through it since it last had a surface
    last  (11)  the frame it was last touched in (10), and whether that was a surface (1)

The frame number wraps after 1024 frames. A cube untouched for exactly that long looks as
if it was touched in this frame, and changes one frame later than it should.

After a surface `away` starts again from 0, so in that case the field is free, and holds
whether the cube is being sent in this frame. That way every reading in a cube gets the
same answer whatever order they come in.

Pass 1 goes over the surfaces. Pass 2 walks from the sensor towards each reading and looks
for cubes that should be full. It steps by 2 cm of depth, not of distance, so it needs no
division and no square root: a step is the ray's own direction times 2 cm.

`near` has one bit for each block of 4x4x4 cubes, set once anything in it is sent. It
never changes an answer. It says where the walk can skip the memory.
"""

import numpy as np

SIDE = 40               # cube, in half millimetres
KEEP = 3
LOOKS = 5
BEHIND = 200            # half millimetres of depth in front of a reading I don't look at
AXIS = (9, 8, 7)        # address bits for x, y and z. Cubes repeat after 2^bits.
F_POSE, F_RAY = 14, 16


def blank(axis=AXIS):
    """(words, near) for a room nothing has been sent about."""
    return np.zeros(1 << sum(axis), np.uint16), np.zeros(1 << (sum(axis) - 6), np.uint8)


def directions(matrix, w, ray_x, ray_y):
    """(start, steps): the sensor's position, and one step for each cell. 14 fraction bits."""
    m = np.asarray(matrix, np.int64)
    start = m[:, 3] * w
    if np.abs(start).max() >= 1 << (15 + F_POSE):
        raise ValueError("the sensor is too far from the middle for 16 bits")
    across = m[:, 0, None] * np.asarray(ray_x, np.int64)[None]
    down = m[:, 1, None] * np.asarray(ray_y, np.int64)[None]
    d = across[:, None, :] + down[:, :, None] + (m[:, 2, None, None] << F_RAY)
    return start, ((d * SIDE) >> F_RAY).reshape(3, -1)


def changes(words, near, points, usable, z, start, steps, now, bits, tally):
    """One frame. Changes `words` and `near`, returns one flag for each reading to send.

    Plain loops, so that Numba can take it as it is. `z` is depth in half millimetres.
    `tally` gets the number of steps, memory reads and memory writes in pass 2.
    """
    bx, by, bz = bits
    mx, my, mz = (1 << bx) - 1, (1 << by) - 1, (1 << bz) - 1
    n = points.shape[1]
    send = np.zeros(n, np.bool_)
    now = now & 1023
    surface, passed = now << 1 | 1, now << 1
    for i in range(n):
        if not usable[i]:
            continue
        x, y, h = ((points[0, i] + 32768) // SIDE) & mx, ((points[1, i] + 32768) // SIDE) & my, ((points[2, i] + 32768) // SIDE) & mz
        at = (x << by | y) << bz | h
        word = int(words[at])
        count, away, last = word & 3, word >> 2 & 7, word >> 5
        if last == surface:
            send[i] = away == 1
            continue
        if not last & 1 and away == LOOKS:
            count = 0                               # looked through often enough
        send[i] = count < KEEP
        if send[i]:
            count += 1
            near[((x >> 2) << (by - 2) | y >> 2) << (bz - 2) | h >> 2] = 1
        words[at] = count | int(send[i]) << 2 | surface << 5
    for i in range(n):
        if not usable[i]:
            continue
        p0, p1, p2 = start[0], start[1], start[2]
        depth = 0
        while depth < z[i] - BEHIND:
            x, y, h = (((p0 >> F_POSE) + 32768) // SIDE) & mx, (((p1 >> F_POSE) + 32768) // SIDE) & my, (((p2 >> F_POSE) + 32768) // SIDE) & mz
            p0, p1, p2, depth = p0 + steps[0, i], p1 + steps[1, i], p2 + steps[2, i], depth + SIDE
            tally[0] += 1
            if not near[((x >> 2) << (by - 2) | y >> 2) << (bz - 2) | h >> 2]:
                continue
            tally[1] += 1
            at = (x << by | y) << bz | h
            word = int(words[at])
            count, away, last = word & 3, word >> 2 & 7, word >> 5
            if last & 1:
                away = 0
            elif away == LOOKS and last != passed:
                continue                            # already marked empty
            if count == 0 or last == surface:
                continue
            send[i] = True
            if last != passed:
                words[at] = count | (away + 1) << 2 | passed << 5
                tally[2] += 1
    return send
