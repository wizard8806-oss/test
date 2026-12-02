"""Remote OPC contract regression, independent of private native profiles."""
import unittest
from build_oshsky_remote_scada import TAGS, WRITABLE
from build_oshsky_remote_opc import validate_remote_tags, rename_saved_tag

def valid():
    return {name:dict(Address=str(address),
            Access="ReadWrite" if name in WRITABLE else "ReadOnly",
            TypeInDevice="uint16",Region="HOLDING_REGISTERS")
            for name,address in TAGS.items()}

class RemoteOPCTests(unittest.TestCase):
    def test_old_native_alias_is_rejected(self):
        tags=valid()
        tags["RemoteAutoHold"]=tags.pop("RemoteAliveCounter")
        with self.assertRaises(ValueError):
            validate_remote_tags(tags)

    def test_correct_contract_passes(self):
        validate_remote_tags(valid())

    def test_heartbeat_is_never_writable(self):
        tags=valid();tags["RemoteAliveCounter"]["Access"]="ReadWrite"
        with self.assertRaises(ValueError):
            validate_remote_tags(tags)

    def test_wrong_address_is_rejected(self):
        tags=valid();tags["RemoteAliveCounter"]["Address"]="3649"
        with self.assertRaises(ValueError):
            validate_remote_tags(tags)

    def test_alias_write_cannot_bypass_protected_range(self):
        for start,kind in ((3640,"uint16"),(3639,"uint32")):
            tags=valid()
            tags["AnotherWriter"]=dict(Address=str(start),Access="ReadWrite",
                TypeInDevice=kind,Region="HOLDING_REGISTERS")
            with self.assertRaises(ValueError):
                validate_remote_tags(tags)

    def test_rename_preserves_every_other_byte(self):
        src=b'{"NameInTree":"RemoteAutoHold","Address":"3648","Access":"ReadOnly"}'
        self.assertEqual(rename_saved_tag(src),
            src.replace(b'"RemoteAutoHold"',b'"RemoteAliveCounter"'))

    def test_missing_or_ambiguous_alias_is_rejected(self):
        for src in (b'{}',b'"RemoteAutoHold","RemoteAutoHold"'):
            with self.assertRaises(ValueError):
                rename_saved_tag(src)

if __name__=="__main__":
    unittest.main()
