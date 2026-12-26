/* R2380..2393 arrive in one batch. A different accepted drive reference
 * must never be labelled as acceptance of the operator's request. */
static void OshFrequencyNotice(IN *p)
{
    unsigned short i, mode = CascadeMode[0];
    if (!LocalWord[54313] || OshManChannel[0] != 1u ||
        mode < 20u || mode > 22u || AlarmWords[2] != 1u ||
        OshManState[8] != NOTICE_TAG) return;
    for (i=0u; i<4u; ++i) {
        unsigned short reason = OshManState[10u+i];
        unsigned short saved = OshManState[4u+i];
        unsigned short item;
        if ((OshManState[i] >= 3u && OshManState[i] <= 9u) &&
            (AlarmWords[0] & (512u << i))) {
            LocalWord[54600+i] = 3u;
            LocalWord[54604+i] = 3u;
            continue;
        }
        if (OshManState[i] == 9u && reason == 4u && saved >= 100u && saved <= 500u) {
            item = 9u;
        } else if (OshManState[i] == 8u && LocalWord[54600+i] == 8u && LocalWord[54604+i] == 8u) {
            if (reason == 4u && saved == 0u) item = 10u;
            else if (reason >= 1u && reason <= 6u) item = reason-1u;
            else if (reason == 90u) item = 6u;
            else if (reason == 100u) item = 7u;
            else continue;
        } else if (OshManState[i] == 7u && saved == 7u &&
                   LocalWord[54600+i] == 7u && LocalWord[54604+i] == 7u) {
            item = 8u;
        } else continue;
        LocalWord[54600+i] = NOTICE_MANUAL + item;
        LocalWord[54604+i] = NOTICE_HOME + item;
    }
}
