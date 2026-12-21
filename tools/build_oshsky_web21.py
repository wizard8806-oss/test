"""Build the TEST_ONLY web reader overlay from a private, previously checked Phone21B tree."""
import argparse
import hashlib
from pathlib import Path
import shutil

ASSETS = Path(__file__).resolve().parents[1] / "assets/scada/oshsky-phone-web21"


def prepare(base, dest):
    if dest.exists() or base.resolve() in dest.resolve().parents:
        raise ValueError("Use a separate new directory")
    shutil.copytree(base, dest)
    for name in ("VIEW.JS", "INDEX.HTM", "GUARD.JS", "READER.PS1", "LAB.PS1"):
        shutil.copyfile(ASSETS/name, dest/name)

    def change(name, old, new):
        p = dest/(name + ".PS1")
        text = p.read_text("utf-8-sig")
        if text.count(old) != (2 if old.startswith("BRIDGE|CHART|WORK|OLD") else 1):
            raise ValueError(name + " base does not match")
        p.write_text(text.replace(old, new), encoding="utf-8-sig")

    change("START", "$stamp21=Get-Date", "$script:PhoneArchiveReady=$false\n$stamp21=Get-Date")
    change("START", "Archive21\n'Archive checked.", '. "$PSScriptRoot\\LAB.PS1"\nPrior21\nArchive21\nConfirm-PhoneHistory\n$script:PhoneArchiveReady=$true\n\'Archive checked.')
    change("BRIDGE", '  PutLabFrame "$dest\\checked.txt" $a', r'''  if(Test-Path "$log\hold"){continue}
  PutLabFrame "$dest\checked.txt" $a
  if(Test-Path "$log\viewer"){
   $js=ConvertTo-Json -InputObject $a -Compress
   PutLabFrame "$log\viewer\NOW.JS" @("snapshot($js);")
   Add-Content "$log\seen.csv" "$run,$seq,$ms,$([datetimeoffset]::Now.ToUnixTimeMilliseconds())"
  }''')
    change("BRIDGE", '$($_.InvocationInfo.ScriptLineNumber)"',
           '$($_.InvocationInfo.ScriptLineNumber) $($_.Exception.GetType().Name) $($_.Exception.Message)"')
    change("CHART", "$pick='1797793534969 4 0'", '''$latest=ReadLabSql 'select episode_id from feed where drive=4 and fault_code=9 order by started_ms desc limit 1'
  $pick="$latest 4 0"''')
    change("WORK", '[IO.File]::AppendAllText("$log\\received.csv"', r'''Add-Content "$log\arrival.csv" "$r,$s,$ms,$([datetimeoffset]::Now.ToUnixTimeMilliseconds())"
  [IO.File]::AppendAllText("$log\received.csv"''')
    change("START", "BRIDGE|CHART|WORK|OLD", "BRIDGE|CHART|WORK|OLD|READER")
    for name in ("LAB.PS1", "READER.PS1"):
        p = dest/name
        p.write_text(p.read_text("utf-8-sig"), encoding="utf-8-sig")
    # The checked EXS changed after recompilation in the guest, never relax the launch guard.
    change("START", "f4a13a719e982ed60668a2f4d356005063525987a37e73efd908eeb3e5b10356",
           "f7c49e730a773a789cb1544a71c24b06191985ca0f53b8646b04d1cc1469c4fb")
    bridge = dest / "BRIDGE.PS1"
    text = bridge.read_text("utf-8-sig")
    marker = 'while(!(Test-Path "$log\\stop"))'
    header, loop = text.split(marker)
    start = loop.index('  if((Get-Date) -ge $due)')
    end = loop.index(' }catch{Add-Content "$log\\errors.txt"', start)
    bridge.write_text(header.split('function ForwardLabEvents')[0] + marker + loop[:start] + loop[end:],
                      encoding="utf-8-sig")
    change("BRIDGE", '  $a=[IO.File]::ReadAllLines($src)', r'''  for($attempt=1;$attempt -le 3;$attempt++){
   try{$a=[IO.File]::ReadAllLines($src);break}
   catch [IO.IOException]{
    if($attempt -eq 3 -or ($_.Exception.HResult -band 65535) -notin 32,33){throw}
    Start-Sleep -Milliseconds 40
   }
  }''')
    # Keep publishing credentials out of the SELECT-only reader.
    (dest/'EPISODE.PS1').write_text(header + r'''
while(!(Test-Path "$log\stop")){
 try{
  Assert-Phone21Offline
  if(Test-Path $src){
   for($attempt=1;$attempt -le 3;$attempt++){
    try{$probe=[IO.File]::ReadAllLines($src);break}
    catch [IO.IOException]{
     if($attempt -eq 3 -or ($_.Exception.HResult -band 65535) -notin 32,33){throw}
     Start-Sleep -Milliseconds 40
    }
   }
   if($probe.Count -eq 14 -and $probe[0] -match '^\d{14}$' -and $probe[1] -match '^\d+$' -and
      $probe[13] -ceq "END$($probe[0])/$($probe[1])" -and $probe[0] -gt $lastRun -and
      [datetime]::ParseExact($probe[0],'yyyyMMddHHmmss',$clock) -ge $begin.AddSeconds(-1)){
    $lastRun=$probe[0]
   }
  }
  if($lastRun){ForwardLabEvents $lastRun}
 }catch{Add-Content "$log\events.err" "$(Get-Date -Format o) $($_.Exception.Message)"}
 Start-Sleep -Seconds 3
}
''', encoding='utf-8-sig')
    change("START", "BRIDGE|CHART|WORK|OLD|READER", "BRIDGE|CHART|WORK|OLD|READER|EPISODE")
    # Children inherit a unique attempt signal. Never stop another run via the shared stop file.
    for worker, root in (("READER", "root"), ("EPISODE", "log")):
        loop = 'while(!(Test-Path "$' + root + r'\stop")){'
        change(worker, loop, loop + """
 if($env:PHONE21_CANCEL -and (Test-Path -LiteralPath $env:PHONE21_CANCEL)){break}""")
    change("READER", 'if(Test-Path "$root\\stop")',
           'if((Test-Path "$root\\stop") -or ($env:PHONE21_CANCEL -and (Test-Path -LiteralPath $env:PHONE21_CANCEL)))')
    for p in sorted(dest.iterdir()):
        if p.suffix in (".JS", ".HTM", ".PS1") and p.name != "GO.PS1":
            print(p.name, hashlib.sha256(p.read_bytes()).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    prepare(args.base, args.dest)
