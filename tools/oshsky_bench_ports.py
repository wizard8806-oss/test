"""Resolve only the two fixed bench ports through the live Windows PnP tree.

No serial handles. Never infer parentage from two unrelated device names.
This check covers identity only, not occupancy, wiring or permission to run.
"""
import ctypes as c
import re
from uuid import UUID


class BindingError(RuntimeError):
    pass


class _Node(c.Structure):
    _fields_ = (("size", c.c_uint32), ("guid", c.c_ubyte * 16),
                ("devinst", c.c_uint32), ("reserved", c.c_size_t))


def _resolve(devices, names, parent, started):
    found = {}
    for port, node in devices:
        if port not in ("COM2", "COM31"):
            continue
        if port in found:
            raise BindingError(port + " ambiguous")
        found[port] = node
    for port in ("COM2", "COM31"):
        if port not in found:
            raise BindingError(port + " missing from present Ports class")
        if not started(found[port]):
            raise BindingError(port + " not started or problem")
    if not re.search(r"\bProlific\b", names(found["COM2"]), re.I):
        raise BindingError("programmer name mismatch")
    node = found["COM31"]
    if not re.search(r"\bMOXA\b", names(node), re.I):
        raise BindingError("adapter child name mismatch")
    for _ in range(6):
        node = parent(node)
        if node is None:
            break
        if re.search(r"\bUPort\s*1130\b", names(node), re.I):
            if not started(node):
                raise BindingError("UPort parent not started or problem")
            return True
    raise BindingError("UPort 1130 missing in COM31 ancestry")


def verify_pair():
    """Enumerate present Ports class nodes, checking PortName and CM parents."""
    import winreg

    setup = c.WinDLL("setupapi.dll", use_last_error=True)
    cm = c.WinDLL("cfgmgr32.dll")
    ptr, word, ref = c.c_void_p, c.c_uint32, c.byref

    def api(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, result
        return fn

    get = api(setup, "SetupDiGetClassDevsW", ptr, ptr, ptr, ptr, word)
    enum = api(setup, "SetupDiEnumDeviceInfo", c.c_int, ptr, word, ptr)
    destroy = api(setup, "SetupDiDestroyDeviceInfoList", c.c_int, ptr)
    key = api(setup, "SetupDiOpenDevRegKey", ptr, ptr, ptr, word, word, word, word)
    prop = api(cm, "CM_Get_DevNode_Registry_PropertyW", word, word, word, ptr, ptr, ptr, word)
    ancestor = api(cm, "CM_Get_Parent", word, ptr, word, word)
    status = api(cm, "CM_Get_DevNode_Status", word, ptr, ptr, word, word)
    invalid = ptr(-1).value

    def names(node):
        result = []
        for code in (13, 1):  # CM_DRP_FRIENDLYNAME, CM_DRP_DEVICEDESC
            buf = c.create_unicode_buffer(1024)
            size, kind = word(c.sizeof(buf)), word()
            if not prop(node, code, ref(kind), buf, ref(size), 0) and kind.value == winreg.REG_SZ:
                result.append(buf.value)
        if not result:
            raise BindingError("no live device description")
        return " ".join(result)

    def parent(node):
        out = word()
        rc = ancestor(ref(out), node, 0)
        if rc:
            raise BindingError(f"parent lookup failed CR {rc}")
        return out.value

    def started(node):
        flags, problem = word(), word()
        rc = status(ref(flags), ref(problem), node, 0)
        if rc:
            raise BindingError(f"status lookup failed CR {rc}")
        return bool(flags.value & 8) and not flags.value & 0x400 and not problem.value

    def devices(handle):
        info = _Node()
        info.size = c.sizeof(info)
        index = 0
        while enum(handle, index, ref(info)):
            index += 1
            # DICS_FLAG_GLOBAL, DIREG_DEV. Read the COM alias only.
            hkey = key(handle, ref(info), 1, 0, 1, winreg.KEY_QUERY_VALUE)
            if hkey == invalid:
                raise BindingError(f"port alias key error {c.get_last_error()}")
            try:
                try:
                    value, kind = winreg.QueryValueEx(hkey, "PortName")
                except FileNotFoundError:
                    continue
                if kind == winreg.REG_SZ:
                    yield value.upper(), info.devinst
            finally:
                winreg.CloseKey(hkey)
        if c.get_last_error() != 259:  # ERROR_NO_MORE_ITEMS
            raise BindingError(f"Ports enumeration error {c.get_last_error()}")

    ports = UUID("4d36e978-e325-11ce-bfc1-08002be10318")
    guid = (c.c_ubyte * 16).from_buffer_copy(ports.bytes_le)
    handle = get(guid, None, None, 2)  # DIGCF_PRESENT
    if handle == invalid:
        raise BindingError(f"Ports class error {c.get_last_error()}")
    try:
        return _resolve(list(devices(handle)), names, parent, started)
    finally:
        destroy(handle)
