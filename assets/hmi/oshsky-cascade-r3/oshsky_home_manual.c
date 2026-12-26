/* Screen 1, read-only. Screen 7 and the PLC still own the existing
 * diagnosis and permissives. Never infer rotation from an issued RUN. */
static void OshHomeManual(IN *p)
{
    unsigned short i, mode = CascadeMode[0];
    for (i=0u; i<4u; ++i) {
        unsigned short role = OshManRole[i];
        unsigned short state = LocalWord[54600+i];
        unsigned short line = MR_UNKNOWN;
        if (!LocalWord[54313]) line = MR_NO_DATA;
        else if (mode == 90u) line = MR_SELECTOR;
        else if (mode == 0u || (mode >= 10u && mode <= 12u)) {
            if (AlarmWords[2] != 0u) line = MR_UPDATING;
            else if (role <= 9u) line = OSH_ROLE_BASE + role;
        } else if (mode >= 20u && mode <= 22u) {
            if (AlarmWords[2] != 1u) line = MR_UPDATING;
            else if (state == 7u && role != 7u) line = MR_UPDATING;
            else if (state == 7u) {
                if (OshManAck[i] > 1u) line = MR_UPDATING;
                else if (!OshManAck[i]) line = OSH_RUN_NO_ACK;
                else if (!LocalBit[2100+i] || OshTelemetry[i] > 5990u ||
                         OshTelemetry[10+i] != (OshTelemetry[i] == 0u ? 1u : 2u))
                    line = OSH_RUN_NO_DATA;
                else if (OshTelemetry[i] == 0u) line = OSH_RUN_ZERO;
                else line = state;
            } else if (state < OSH_ROLE_BASE) line = state;
        }
        LocalWord[54604+i] = line;
    }
}
