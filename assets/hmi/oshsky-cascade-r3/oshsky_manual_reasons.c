/* Screen 7 only. The button still reads M1530+i directly. Never synthesize
 * a ready state. The original word values 1..8 belong to the PLC. */
static unsigned short OshManualReason(IN *p, unsigned short i)
{
    unsigned short mode = CascadeMode[0], alarm = AlarmWords[0];
    unsigned short state = OshManState[i], role = OshManRole[i];
    unsigned short held = OshResetStatus[16+i], phase = OshResetStatus[1];
    unsigned short stop = OshManStop[1] || (i == 3u && OshManStop[0]);
    unsigned short unavailable = alarm & ((32u | 512u) << i);

    /* OshNativeFault clears this on a link, map, clock or heartbeat failure. */
    if (!LocalWord[54313]) return MR_NO_DATA;
    if (OshManChannel[0] == 0u) return MR_NO_CHANNEL;
    if (OshManChannel[0] != 1u || state > 8u) return MR_UNKNOWN;
    if (state != 0u && state != 6u) return state;

    /* A direct selector indication takes precedence over the default word. */
    if (mode == 90u) return MR_SELECTOR;
    if (mode == 0u) return MR_NEUTRAL;
    if (mode >= 10u && mode <= 12u) return MR_AUTO;
    if (mode < 20u || mode > 22u || AlarmWords[2] != 1u) return MR_UNKNOWN;
    if (alarm & 4u) return MR_ESTOP;
    if (alarm & 2u) return MR_DRY;
    if (alarm & 1u) return MR_PHASE;
    if (alarm & 16u) return MR_PRESSURE;
    if (mode == 20u) return MR_NOT_ARMED;

    if (OshResetStatus[0] != 27429u || held > 1u || role > 9u ||
        OshManStop[1] > 1u || (i == 3u && OshManStop[0] > 1u) ||
        OshManAck[i] > 1u) return MR_UNKNOWN;
    /* Avoid a stale ready caption during a change between batches. */
    if (state == 6u) {
        if (held || stop || role == 8u || role == 7u || !OshManAck[i] ||
            LocalBit[2160+i] || unavailable) return MR_UPDATING;
        return state;
    }
    if (held) {
        if (OshResetStatus[3] == i+1u &&
            (phase == 2u || phase == 3u || phase == 4u || phase == 8u))
            return MR_RESET;
        if (!LocalBit[2164+i]) return MR_HELD;
        return LocalBit[2160+i] ? MR_FAULT : MR_HELD_ZERO;
    }
    if (role == 8u) return MR_MODE_LOCK;
    if (OshManStop[1]) return MR_COMMON_STOP;
    if (i == 3u && OshManStop[0]) return MR_PUMP_STOP;
    /* Only pump 4 has a direct individual STOP mirror. A prepared drive
     * with state 0 can suggest a short STOP pulse, never prove its source. */
    if (LocalBit[2160+i]) return MR_FAULT;
    if (OshManAck[i] && (role == 5u || role == 6u || role == 9u) && !unavailable)
        return MR_POSSIBLE_STOP;
    return MR_UNKNOWN;
}

static void OshManualDisplay(IN *p)
{
    unsigned short i;
    for (i=0u; i<4u; ++i) LocalWord[54600+i] = OshManualReason(p, i);
}
