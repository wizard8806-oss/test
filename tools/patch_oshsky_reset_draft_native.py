"""Preserve r8 native scripts except the stale reset-terminal ticket guard."""
import hashlib

from patch_oshsky_scada_radio_reader import pack, parse_scripts

SOURCE_SHA = "33f74dcc99727a44d5154388a91bbc064d3a406d8b4b3e86e355f44cb66e3380"
OLD = "     or ((Phase=6) and (Source=2) and (Drive=ResetDraftDrive))"
NEW = "     or ((Phase=6) and (Source=2) and (Drive=ResetDraftDrive) and (Ticket<>ResetBaseTicket))"


def patch(raw):
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
        raise ValueError("Expected preserved r8 scripts; keep newer buffers separately")
    before = parse_scripts(raw)
    row, = [r for r in before if r[1] == "StationDiagnostics"]
    if row[3].count(OLD) != 1:
        raise ValueError("Expected one reviewed reset discard condition")
    updated = [NEW if line == OLD else line for line in row[3]]
    block = pack(row[3])
    if raw.count(block) != 1:
        raise ValueError("Ambiguous native script record")
    result = raw.replace(block, pack(updated))
    after = parse_scripts(result)
    expected = [(ident, name, head, updated if name == row[1] else lines)
                for ident, name, head, lines in before]
    if after != expected:
        raise ValueError("Unexpected change outside the reviewed native script line")
    return result
