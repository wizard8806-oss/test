/* Runs the production SKTOOL C function with local memory and one-shot sinks. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
typedef int IN;
static unsigned short LocalWord[65536], LocalBit[65536], OshResetStatus[20];
static unsigned short OshFault[32], OshContract[8], MapVersion;
static unsigned short InfoBCD(unsigned short x) {return (x>>4)*10u+(x&15u);}
static unsigned short OshFaultLabel(unsigned short x) {return x;}
#include "../assets/hmi/oshsky-cascade-r3/oshsky_selective_reset.c"

static void scan(void) {OshSelectiveReset(NULL);}
int main(void)
{
    unsigned i;
    MapVersion=32; OshContract[0]=27110; OshResetStatus[0]=27429; OshFault[0]=27428;
    LocalWord[60005]=0x26; LocalWord[60004]=0x11; LocalWord[60003]=0x28;
    LocalWord[60002]=0x19; LocalWord[60001]=0x12; LocalWord[60000]=0x10;
    LocalBit[60107]=1; LocalBit[2167]=1; OshFault[5]=9;
    LocalBit[2253]=1; LocalBit[2254]=1;
    scan();
    assert(!LocalBit[2255] && !LocalBit[2256] && LocalBit[2263]);
    assert(!LocalBit[2260] && !LocalBit[2261] && !LocalBit[2262]);
    LocalBit[2253]=1;scan();assert(LocalWord[54500]==4 && LocalBit[2255]);
    assert(LocalWord[54505]==24 && LocalWord[54502]==4 && LocalWord[54504]==9);
    assert(LocalWord[51401]==1 && LocalWord[51413]==23 && LocalWord[51414]==9);
    LocalBit[2255]=0;OshResetStatus[1]=1;OshResetStatus[2]=1;OshResetStatus[3]=4;
    OshResetStatus[4]=17;OshResetStatus[5]=9;scan();
    assert(LocalBit[2264] && LocalWord[54505]==2 && LocalWord[51401]==2);
    assert(LocalWord[54515]==26 && LocalWord[54516]==11 && LocalWord[54517]==28);
    LocalBit[2254]=1;scan();assert(LocalBit[2256] && LocalWord[54501]==17);
    assert(LocalWord[54505]==26 && LocalWord[54504]==9);
    LocalBit[2256]=0;LocalBit[2254]=1;scan();assert(!LocalBit[2256]);
    OshResetStatus[1]=5;scan();scan();assert(LocalWord[54505]==6 && LocalWord[51401]==3);
    LocalBit[2257]=1;scan();assert(LocalWord[54513]==2);
    LocalBit[2257]=1;scan();assert(LocalWord[54513]==23);
    LocalBit[60107]=0;LocalBit[2254]=1;scan();assert(!LocalBit[2255] && !LocalBit[2256]);
    assert(LocalBit[2267] && LocalBit[2268] && LocalWord[54505]==0);
    LocalBit[60107]=1;LocalBit[2253]=1;scan();assert(!LocalBit[2255]);
    LocalBit[2253]=1;scan();assert(LocalBit[2255]);LocalBit[2255]=0;
    OshResetStatus[1]=1;OshResetStatus[2]=2;OshResetStatus[4]=18;
    LocalBit[2254]=1;scan();assert(!LocalBit[2256] && !LocalBit[2264]);
    OshResetStatus[1]=6;OshResetStatus[6]=7;scan();assert(LocalWord[54505]==14);
    OshFault[5]=0;OshResetStatus[19]=1;OshResetStatus[5]=0;OshResetStatus[1]=9;scan();
    assert(LocalWord[54505]==22 && LocalBit[2263]);
    for (i=19;i<33;i++) {OshResetStatus[4]=i;scan();}
    assert(LocalWord[51401]==8 && LocalWord[51410]==32 && LocalWord[51487]==25);
    OshResetStatus[1]=0; OshFault[5]=9; LocalWord[60001]=0x59; LocalWord[60000]=0x50;
    LocalBit[2253]=1;scan(); LocalBit[2255]=0; LocalBit[2253]=1;scan();
    assert(!LocalBit[2255] && LocalWord[54505]==24);
    LocalWord[60001]=0; LocalWord[60000]=0x21;scan();
    assert(LocalWord[54505]==25 && LocalWord[51413]==25 && LocalWord[54500]==0);
    OshResetStatus[1]=1;OshResetStatus[2]=1;OshResetStatus[4]=33;scan();
    assert(!LocalBit[2264] && !LocalBit[2256]);
    OshResetStatus[1]=0;scan(); LocalBit[2253]=1;scan();LocalBit[2255]=0;
    OshResetStatus[1]=1;OshResetStatus[4]=34;OshResetStatus[5]=9;scan();
    LocalBit[2254]=1;scan();assert(LocalBit[2256]);LocalBit[2256]=0;
    LocalWord[60000]=0x52;scan();
    assert(LocalWord[54505]==27 && LocalWord[51413]==27 && !LocalBit[2264] && LocalWord[54501]==0);
    OshResetStatus[1]=5;scan();assert(LocalWord[54505]==6);
    puts("PASS: four local guards, explicit confirmation, same-source ticket, reconnect, retained event history and clock, read-only reconciliation.");
    return 0;
}
