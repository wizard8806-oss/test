/* Isolated PLC replies and local one-shot transfer sinks for the r1i macro. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
typedef int IN;
static unsigned short LocalWord[65536], LocalBit[65536];
static unsigned short OshResetStatus[40], OshFault[32], OshContract[8], MapVersion;
static unsigned short InfoBCD(unsigned short x){ return (x >> 4)*10u+(x&15u); }
static unsigned short OshFaultLabel(unsigned short code){ return code; }
static void OshResetHistory(IN *p,unsigned short t,unsigned short o,unsigned short d,unsigned short s,unsigned short c){}
#include "../assets/hmi/oshsky-cascade-r3/oshsky_one_click_reset.c"

static unsigned prepares, commits;
static void scan(unsigned click){
    if (click) LocalBit[2249+click]=1;
    OshSelectiveReset(NULL);
    if (LocalBit[2255]) { ++prepares; LocalBit[2255]=0; }
    if (LocalBit[2256]) { ++commits; LocalBit[2256]=0; }
}
int main(void){
    unsigned i,j;
    MapVersion=32; OshContract[0]=27110; OshResetStatus[0]=27429;
    OshFault[0]=27428; LocalBit[60107]=1;
    for(i=0;i<4;i++){LocalBit[2164+i]=1;OshFault[2+i]=9;}
    scan(1); assert(!prepares && !commits);
    for(i=1;i<=4;i++){
        OshResetStatus[1]=6; OshResetStatus[6]=4; scan(i);
        assert(prepares==i && LocalWord[54500]==i);
        scan(i); assert(prepares==i && commits==i-1);
        OshResetStatus[1]=1;OshResetStatus[2]=1;OshResetStatus[3]=i;
        OshResetStatus[4]=i;OshResetStatus[5]=9;scan(0);
        assert(commits==i && LocalWord[54501]==i);
        for(j=0;j<10;j++) scan(i);
        assert(commits==i && prepares==i);
        OshResetStatus[1]=6;OshResetStatus[6]=9;scan(0);
        assert(OshFault[1+i]==9);
    }
    scan(1); assert(prepares==5);
    LocalBit[60107]=0;scan(0);LocalBit[60107]=1;
    OshResetStatus[1]=1;OshResetStatus[3]=1;OshResetStatus[4]=5;
    scan(1);scan(0);assert(commits==4 && prepares==5);
    OshResetStatus[1]=6;scan(1);
    LocalWord[60000]=0x31;scan(0);assert(LocalWord[54505]==25);
    scan(1);assert(prepares==7);
    OshResetStatus[1]=1;OshResetStatus[4]=6;OshResetStatus[2]=2;
    scan(0);assert(commits==4);
    OshResetStatus[1]=5;OshFault[2]=0;scan(1);
    assert(!LocalBit[2260] && prepares==7);
    /* A cleared drive can still be held out by the PLC after an earlier fault.
     * Its diagnostic action must retain the existing zero-code reconciliation. */
    OshResetStatus[1]=9;OshResetStatus[2]=1;OshResetStatus[3]=1;
    OshResetStatus[4]=8;OshResetStatus[5]=0;OshResetStatus[16]=1;
    scan(0);assert(LocalBit[2260] && prepares==7 && commits==4);
    scan(1);assert(prepares==8 && commits==4);
    OshResetStatus[1]=1;OshResetStatus[4]=9;scan(0);
    assert(commits==5 && LocalWord[54501]==9);
    OshResetStatus[1]=9;OshResetStatus[16]=0;scan(0);
    scan(1);assert(!LocalBit[2260] && prepares==8 && commits==5);
    puts("PASS: four addresses, stale terminal ticket, double click, held input while pending, timeout, foreign ticket, reconnect, fault retention, zero and retained-inhibit reconciliation.");
    return 0;
}
