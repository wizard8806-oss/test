/** Three artificial FC03 reads through the isolated Gateway. No physical peer.
 *  Only the source knows which read produced the second delivered image.
 */
public final class SnapshotReplay {
    static byte[] image(int version) {
        int[] words = {version, 0x534e, 5, 1, 232, 1, 0, 287, 2, 0, version};
        byte[] bytes = new byte[3 + 2 * words.length];
        bytes[0] = 1;
        bytes[1] = 3;
        bytes[2] = (byte)(2 * words.length);
        for (int i = 0; i < words.length; i++) {
            bytes[3 + 2*i] = (byte)(words[i] >>> 8);
            bytes[4 + 2*i] = (byte)words[i];
        }
        return GatewayLab.crc(bytes);
    }

    static void run(String origin, int gap) throws Exception {
        GatewayLab.require(origin.matches("old|new") && (gap == 0 || gap == 67), "scenario");
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        EveningReplay.Observer peer = new EveningReplay.Observer();
        peer.expected = BridgeReplay.block(27).query;
        GatewayLab.init(0, peer);
        try {
            System.out.println("READY");
            CombinedReplay.emit(CombinedReplay.sent(3000), 319, image(40));
            CombinedReplay.sent(3000);
            // One publication per simulated acquisition, with no fixed wall-clock cadence.
            // In the new case the second read is lost before acquisition.
            byte[] saved = origin.equals("old") ? image(42) : null;
            long retry = CombinedReplay.sent(18000);
            byte[] data = saved != null ? saved : image(42);
            if (gap > 0) CombinedReplay.emit(retry, 319-gap, new byte[]{0});
            CombinedReplay.emit(retry, 319, data);
            GatewayLab.require(System.in.read() == 'X' && GatewayLab.tx.isEmpty(), "unexpected request");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 2, "arguments");
            run(args[0], Integer.parseInt(args[1]));
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
