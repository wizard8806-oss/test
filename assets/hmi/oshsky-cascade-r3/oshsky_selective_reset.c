/* The panel keeps eight operator requests/results with its own calendar time.
 * Screen25 can review these even after the PLC route is lost. */
static void OshResetHistory(IN *p, unsigned short ticket, unsigned short owner,
                            unsigned short drive, unsigned short state, unsigned short code)
{
    unsigned short j;
    if (LocalWord[51400]!=27429u || LocalWord[51401]>8u) {
        LocalWord[51401]=0u;
        LocalWord[51400]=27429u;
    }
    if (LocalWord[51401] && LocalWord[51410]==ticket && LocalWord[51411]==owner
        && LocalWord[51412]==drive && LocalWord[51413]==state && LocalWord[51414]==code) return;
    for (j=88u;j>11u;--j) LocalWord[51409+j]=LocalWord[51398+j];
    LocalWord[51410]=ticket;
    LocalWord[51411]=owner;
    LocalWord[51412]=drive;
    LocalWord[51413]=state;
    LocalWord[51414]=code;
    for (j=0u;j<6u;++j) LocalWord[51415+j]=InfoBCD(LocalWord[60005-j]);
    if (LocalWord[51401]<8u) ++LocalWord[51401];
}

/* Screen24. Both write transfers are native one-shot WORD transfers. */
static void OshSelectiveReset(IN *p)
{
    static unsigned short initialized, previousLink, previousTicket, previousPhase, localTicket, historyIndex;
    static unsigned short pending, pickedDrive, pickedCode, pickedAt;
    unsigned short phase, owner, drive, ticket, reason, online, ownFault, code;
    unsigned short i, clicked, count, confirmed, now;
    phase = OshResetStatus[1];
    owner = OshResetStatus[2];
    drive = OshResetStatus[3];
    ticket = OshResetStatus[4];
    code = OshResetStatus[5];
    reason = OshResetStatus[6];
    now = 60u*InfoBCD(LocalWord[60001])+InfoBCD(LocalWord[60000]);
    online = LocalBit[60107] && MapVersion == 32u && OshContract[0] == 27110u
          && OshResetStatus[0] == 27429u && OshFault[0] == 27428u
          && LocalWord[54308]!=1u && LocalWord[54308]!=2u;
    clicked = 0u;
    count = 0u;
    for (i=0u; i<4u; ++i) {
        if (LocalBit[2250+i]) { clicked=i+1u; ++count; }
        LocalBit[2250+i]=0;
    }
    confirmed=LocalBit[2254];
    LocalBit[2254]=0;
    if (!initialized || !online || !previousLink) {
        pending=0u;
        localTicket=0u;
        LocalBit[2255]=0;
        LocalBit[2256]=0;
        LocalWord[54500]=0u;
        LocalWord[54501]=0u;
        initialized=1u;
        count=0u;
        confirmed=0u;
    }
    for (i=0u; i<4u; ++i) {
        ownFault = LocalBit[2164+i] && (OshFault[2+i]!=0u || OshResetStatus[16+i]==1u);
        LocalBit[2260+i] = online && ownFault && pending!=24u && pending!=26u
                         && (phase==0u || phase==5u || phase==6u || phase==9u);
    }
    if (online && count==1u && !confirmed && LocalBit[2260+clicked-1u]
        && !LocalBit[2255] && !LocalBit[2256]) {
        pickedDrive=clicked;
        pickedCode=OshFault[2+clicked-1u];
        previousTicket=ticket;
        previousPhase=phase;
        pickedAt=now;
        pending=24u;
        localTicket=0u;
        LocalWord[54500]=clicked;
        LocalBit[2255]=1;
        OshResetHistory(p,0u,1u,clicked,23u,pickedCode);
    }
    if (online && pending && (phase!=previousPhase || ticket!=previousTicket)) {
        if (pending==24u && phase==1u && owner==1u && drive==pickedDrive
            && ticket && ticket!=previousTicket && (now+3600u-pickedAt)%3600u<30u)
            localTicket=ticket;
        pending=0u;
    }
    if ((pending==24u || pending==26u) && (now+3600u-pickedAt)%3600u>=30u) {
        ++pending;
        LocalBit[2255]=0; LocalBit[2256]=0;
        LocalWord[54500]=0u; LocalWord[54501]=0u;
        OshResetHistory(p,pending==25u ? 0u : previousTicket,1u,pickedDrive,pending,pickedCode);
    }
    if (phase!=1u || owner!=1u || ticket!=localTicket) localTicket=0u;
    LocalBit[2264]=online && localTicket && drive>=1u && drive<=4u
                   && LocalBit[2164+drive-1u] && OshFault[2+drive-1u]==code;
    if (confirmed && count==0u && LocalBit[2264] && !LocalBit[2255] && !LocalBit[2256]) {
        LocalWord[54501]=localTicket;
        LocalBit[2256]=1;
        pickedAt=now; previousPhase=phase; previousTicket=ticket; pending=26u;
        localTicket=0u;
        LocalBit[2264]=0;
    }
    LocalWord[54502]=online ? drive : 0u;
    LocalWord[54503]=online ? owner : 0u;
    LocalWord[54504]=online ? code : 0u;
    LocalBit[2265]=online && phase!=0u && code!=0u;
    LocalWord[54506]=OshFaultLabel(code);
    if (!online) LocalWord[54505]=0u;
    else if (phase==0u) LocalWord[54505]=1u;
    else if (phase==1u) LocalWord[54505]=code ? 2u : 21u;
    else if (phase==2u) LocalWord[54505]=3u;
    else if (phase==3u) LocalWord[54505]=4u;
    else if (phase==4u || phase==8u) LocalWord[54505]=5u;
    else if (phase==5u) LocalWord[54505]=6u;
    else if (phase==6u && reason<=13u) LocalWord[54505]=7u+reason;
    else if (phase==9u) LocalWord[54505]=22u;
    else LocalWord[54505]=7u;
    if (online && drive>=1u && drive<=4u &&
        (phase==1u || phase==5u || phase==6u || phase==9u) &&
        (LocalWord[51400]!=27429u || LocalWord[51402]!=ticket || LocalWord[51403]!=owner ||
         LocalWord[51404]!=drive || LocalWord[51405]!=LocalWord[54505] || LocalWord[51406]!=code)) {
        OshResetHistory(p,ticket,owner,drive,LocalWord[54505],code);
        LocalWord[51402]=ticket; LocalWord[51403]=owner; LocalWord[51404]=drive;
        LocalWord[51405]=LocalWord[54505]; LocalWord[51406]=code;
    }
    if (online && pending) {
        LocalWord[54502]=pickedDrive; LocalWord[54503]=1u; LocalWord[54504]=pickedCode;
        LocalWord[54505]=pending; LocalWord[54506]=OshFaultLabel(pickedCode);
        LocalBit[2265]=(pickedCode!=0u);
    }
    LocalBit[2267]=LocalWord[51400]==27429u && LocalWord[51401]>1u && LocalWord[51401]<=8u;
    if (LocalBit[2257] && LocalBit[2267]) historyIndex=(historyIndex+1u)%LocalWord[51401];
    LocalBit[2257]=0;
    LocalBit[2268]=LocalWord[51400]==27429u && LocalWord[51401]>0u && LocalWord[51401]<=8u;
    if (LocalBit[2268]) {
        if (historyIndex>=LocalWord[51401]) historyIndex=0u;
        for (i=0u;i<11u;++i) LocalWord[54510+i]=LocalWord[51410+11u*historyIndex+i];
    }
    previousLink=online;
}
