import java.io.BufferedReader;
import java.io.InputStreamReader;

/** A single artificial FC03 transaction in a loopback-only lab. */
public final class CrcReplay {
    static void run(String[] args) throws Exception {
        GatewayLab.require(args.length == 2, "arguments");
        String fault = args[0];
        int index = Integer.parseInt(args[1]);
        // Expected size, first portion from request, then gap from prefix.
        int[][] cases = {{9,301,207}, {57,101,253}, {15,216,99}, {17,74,177}, {9,5,1214},
                         {9,252,945}, {9,252,1650}};
        GatewayLab.require(index >= 0 && index < cases.length, "case");
        GatewayLab.require(fault.matches("zero|badcrc|twoZeros"), "fault");
        GatewayLab.stock();
        int[] c = cases[index];
        LateReplies.Block block = BridgeReplay.block(c[0]);
        EveningReplay.Observer peer = new EveningReplay.Observer();
        peer.expected = block.query;
        GatewayLab.port = LateReplies.LAB_PORT;
        GatewayLab.init(0, peer);
        try {
            BufferedReader ctrl = new BufferedReader(new InputStreamReader(System.in, "US-ASCII"));
            System.out.println("READY");
            long sent = CombinedReplay.sent(3000);
            byte[] frame = block.reply(3000);
            if (fault.equals("badcrc")) frame[frame.length - 1] ^= 1;
            GatewayLab.waitUntil(sent + c[1] * 1000000L);
            GatewayLab.gateway.writeData(new byte[]{0});
            if (fault.equals("twoZeros")) GatewayLab.gateway.writeData(new byte[]{0});
            long prefix = System.nanoTime();
            GatewayLab.waitUntil(prefix + c[2] * 1000000L);
            long body = System.nanoTime();
            GatewayLab.gateway.writeData(frame);
            System.out.println("EMITTED " + ((body - prefix) / 1000000L));
            GatewayLab.require("done".equals(ctrl.readLine()), "missing completion");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra request");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            run(args);
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
