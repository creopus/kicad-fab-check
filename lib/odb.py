"""The netlist in an ODB++ job, as records lib/ipc356.py compares.

Usage: python -I odb.py <job: .tgz, .tar, .zip or a folder> [step]

An ODB++ job gives each component's pins with their nets (steps/<step>/layers/<component layer>/components, the nets
numbered as steps/<step>/eda/data lists them) and the vias with theirs (the points of steps/<step>/netlists/cadnet/
netlist marked v). They are read into the records lib/ipc356.py uses: pins (reference, pin, net, position) and vias
(net, position, drill). The job lists no unplated holes; the drill check compares those. Units: each file's UNITS
line (INCH or MM), else the job's misc/info. The archive is read in place: nothing is extracted to disk.
"""
import os
import re
import sys
import tarfile
import zipfile


def open_job(path):
    """(read(member) -> bytes, [member paths with forward slashes]) for the files of a job"""
    if os.path.isdir(path):
        files = {}
        for root, _, names in os.walk(path):
            for n in names:
                full = os.path.join(root, n)
                files[os.path.relpath(full, path).replace(os.sep, "/")] = full
        return (lambda m: open(files[m], "rb").read()), list(files)
    if zipfile.is_zipfile(path):
        z = zipfile.ZipFile(path)
        return (lambda m: z.read(m)), [n for n in z.namelist() if not n.endswith("/")]
    t = tarfile.open(path, "r:*")
    members = {m.name.lstrip("./"): m for m in t.getmembers() if m.isfile()}

    def read(m):
        f = t.extractfile(members[m])
        assert f is not None
        return f.read()
    return read, list(members)


def is_job(path):
    """True for an ODB++ job: a folder or archive holding steps/<step>/eda/data"""
    if os.path.isdir(path):
        return any(os.path.isdir(os.path.join(r, "steps")) for r, _, _ in os.walk(path))
    if re.search(r"\.(tgz|tar\.gz|tar|zip)$", path, re.I):
        try:
            _, names = open_job(path)
        except (tarfile.TarError, zipfile.BadZipFile, OSError):
            return False
        return any(re.search(r"(^|/)steps/[^/]+/eda/data$", n) for n in names)
    return False


def unit(text, default):
    """mm per file unit, from a UNITS line"""
    m = re.search(r"^\s*U(?:NITS)?\s*[= ]\s*(INCH|MM)\b", text, re.M | re.I)
    return (25.4 if m.group(1).upper() == "INCH" else 1.0) if m else default


def read(path, step=None):
    """{"nm_per_unit", "records", "has_holes", "format", "step"} in lib/ipc356.py's form (positions and drills in nm)"""
    get, names = open_job(path)
    text = lambda m: get(m).decode("latin-1")
    steps = sorted({m.group(2): m.group(1) for n in names
                    for m in [re.search(r"(^|.*/)steps/([^/]+)/eda/data$", n)] if m}.items())
    if not steps:
        raise SystemExit(f"{path}: no steps/<step>/eda/data: is it an ODB++ job?")
    if step is None:
        pick = [s for s in steps if s[0].lower() == "pcb"] or (steps if len(steps) == 1 else [])
        if not pick:
            raise SystemExit(f"{path}: steps {[s[0] for s in steps]}; say which in the design file (odb_step)")
        step = pick[0][0]
    prefix = dict(steps).get(step)
    if prefix is None:
        raise SystemExit(f"{path}: no step {step!r}; it has {[s[0] for s in steps]}")
    info = next((n for n in names if n == prefix + "misc/info"), None)
    default = unit(text(info), 25.4) if info else 25.4
    base = f"{prefix}steps/{step}/"

    eda = text(base + "eda/data")
    nets = [line[4:].split(";")[0].strip() for line in eda.splitlines() if line.startswith("NET ")]
    blank = lambda n: "" if n.upper() in ("$NONE$", "") else n
    recs = []
    for n in sorted(names):
        if not re.fullmatch(re.escape(base) + r"layers/[^/]+/components", n):
            continue
        comp = text(n)
        u = unit(comp, default)
        ref = None
        for line in comp.splitlines():
            if line.startswith("CMP "):
                f = line.split(";")[0].split()
                ref = f[6] if len(f) > 6 else None
            elif line.startswith("TOP ") and ref:
                f = line.split()
                if len(f) < 8:
                    continue
                k = int(f[6])
                pin = f[8] if len(f) > 8 else f[1]
                recs.append({"op": "327", "net": blank(nets[k]) if 0 <= k < len(nets) else "", "ref": ref,
                             "pin": pin[:4], "x": round(float(f[2]) * u * 1e6), "y": round(float(f[3]) * u * 1e6),
                             "drill": 0, "plated": ""})
    cad = base + "netlists/cadnet/netlist"
    if cad in names:
        net = text(cad)
        u = unit(net, default)
        table = {}
        for line in net.splitlines():
            if line.startswith("$"):
                k, _, name = line[1:].partition(" ")
                table[k] = name.strip()
                continue
            f = line.split()
            if len(f) > 4 and f[0].isdigit() and "v" in f[5:]:
                recs.append({"op": "317", "net": blank(table.get(f[0], "")), "ref": "VIA", "pin": "",
                             "x": round(float(f[2]) * u * 1e6), "y": round(float(f[3]) * u * 1e6),
                             "drill": round(2 * float(f[1]) * u * 1e6), "plated": "P"})
    return {"nm_per_unit": 1, "records": recs, "has_holes": False, "format": "ODB++", "step": step}


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    r = read(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
    pins = sum(1 for x in r["records"] if x["ref"] != "VIA")
    vias = len(r["records"]) - pins
    print(f"step {r['step']}: {pins} pins, {vias} vias, "
          f"{len({x['net'] for x in r['records'] if x['net']})} nets")
