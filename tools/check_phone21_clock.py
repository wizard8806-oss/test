import sqlite3,csv
from pathlib import Path
db=sqlite3.connect(':memory:')
db.execute("attach database ':memory:' as oshsky_phone_test_only")
db.execute("create table oshsky_phone_test_only.feed(episode_id,drive,kind,fault_code,started_ms,cleared_ms,acknowledged_ms)")
db.execute("create table oshsky_phone_test_only.reading(observed_ms,drive,run_id,seq,hz,amps,pressure_bar,accepted_bar)")
for i,t in enumerate([1797793534969,1797793715165]):
 db.execute("insert into oshsky_phone_test_only.feed values (?,4,'FAULT',9,?,?,?)",(11+i,t,t+4500,None if not i else t+5800))
for n in range(1,5):
 for r in list(csv.reader(open(f'docs/reports/oshsky-phone-view-21/drive{n}.csv',encoding='utf-8-sig')))[1:]:
  db.execute('insert into oshsky_phone_test_only.reading values(?,?,?,?,?,?,?,?)',[int(x) for x in r[:4]]+[float(x) if x not in ('','NULL') else None for x in r[4:8]])
sql=Path('assets/scada/oshsky-phone-20261220/viewer-event-clock.sql').read_text()
def query(i,n,t=None,w=900000):return db.execute(sql,(i,n,t,w)).fetchall()
for n in range(1,5):
 a=query(11,n);b=query(12,n)
 assert a and b and a==query(11,n) and a[0][6] is None and b[0][6]==1797793720965
 assert sum(r[-1] for r in a)==1
 assert all(r[7]==n for r in a)
assert not query(11,5) and not query(13,1) and not query(11,1,None,0)
r={p[9]:p for p in query(11,4)}
assert r[915][11] is None and r[930][11]==0 and r[932][11]==35 and r[932][13] is None
assert all(r[k][-5]=='TIME' and r[k][-6]==v for k,v in [(1546,14000),(1785,10000)])
assert [p[9] for p in query(11,2,r[930][10]) if p[-1]]==[930]
print('SQLite fixture PASS')

# The nearest point is context only. A cursor inside a gap has no current reading.
gap = query(11,4,r[1546][10]-7000)
assert all(x[-3:-1] == (0,0) for x in gap)
assert sum(x[-1] for x in gap)==1
# Synthetic collision, distinct sequence numbers at one time.
t=r[1785][10]
for seq in range(1786,1796):
 db.execute('delete from oshsky_phone_test_only.reading where drive=4 and seq=?',(seq,))
 db.execute('insert into oshsky_phone_test_only.reading values(?,?,?,?,?,?,?,?)',(t,4,r[1785][8],seq,35,11,3.8,4.3))
matches=[x for x in query(11,4,t) if x[-3]]
assert [x[9] for x in matches]==list(range(1785,1796))
assert all(x[-2]==11 for x in matches)
print('Gap and 11-way collision PASS')
