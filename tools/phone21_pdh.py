import ctypes as c,time,csv,datetime,os
from pathlib import Path
u=c.windll.pdh
q=c.c_void_p()
assert not u.PdhOpenQueryW(None,0,c.byref(q))
class V(c.Structure):_fields_=[('status',c.c_ulong),('value',c.c_double)]
cs={}
def add(k,p):
 a=c.c_void_p()
 if not u.PdhAddEnglishCounterW(q,p,0,c.byref(a)):cs[k]=a
for k,n in zip(['freeMB','commit','limit','pagesin','pageReads'],['Available MBytes','Committed Bytes','Commit Limit','Pages Input/sec','Page Reads/sec']):add(k,'\\Memory\\'+n)
add('cpu',r'\Processor(_Total)\% Processor Time')
for d in ['C','E']:
 for k,n in zip(['read_s','write_s','queue','bytes'],['Avg. Disk sec/Read','Avg. Disk sec/Write','Current Disk Queue Length','Disk Bytes/sec']):add(d+k,'\\LogicalDisk('+d+':)\\'+n)
for name in ['vmware-vmx','System','MsMpEng','python','SearchIndexer','chrome','svchost','powershell','codex','msedge','mysqld']:
 add(name,'\\Process('+name+')\\IO Data Bytes/sec')
import sys
p=Path(sys.argv[1])
with p.open('x',newline='') as f:
 w=csv.writer(f);w.writerow(['local','dt',*cs]);t=start=time.perf_counter();i=0
 while time.perf_counter()-start<3600 and not p.with_suffix('.stop').exists():
  u.PdhCollectQueryData(q);now=time.perf_counter();r=[datetime.datetime.now().isoformat(timespec='milliseconds'),round(now-t,3)];t=now
  for a in cs.values():
   v=V();ret=u.PdhGetFormattedCounterValue(a,0x200,None,c.byref(v));r.append('' if ret or v.status>1 else round(v.value,5))
  w.writerow(r);i+=1
  if i%5==0:f.flush()
  time.sleep(max(0,t+1-time.perf_counter()))
