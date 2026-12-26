/* Diagnostic overlay only. No new outputs or permissives. */
static void OshFrequencyNotice(IN *p)
{
    unsigned short i, mode = CascadeMode[0];
    if (!LocalWord[54313] || OshManChannel[0] != 1u ||
        mode < 20u || mode > 22u || AlarmWords[2] != 1u ||
        OshManState[8] != NOTICE_TAG) return;
    for (i=0u; i<4u; ++i) {
        unsigned short reason = OshManState[i+4u];
        unsigned short item;
        if (OshManState[i] == 8u && LocalWord[54600+i] == 8u && LocalWord[54604+i] == 8u) {
            if (reason >= 1u && reason <= 6u) item = reason-1u;
            else if (reason == 90u) item = 6u;
            else if (reason == 100u) item = 7u;
            else continue;
        } else if (OshManState[i] == 7u && reason == 7u &&
                   LocalWord[54600+i] == 7u && LocalWord[54604+i] == 7u) {
            item = 8u;
        } else continue;
        LocalWord[54600+i] = NOTICE_MANUAL + item;
        LocalWord[54604+i] = NOTICE_HOME + item;
    }
}
