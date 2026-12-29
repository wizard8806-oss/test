import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.Arrays;

/** Two uninterrupted 18-read cycles then an equal-shape or damaged reply.
 *  Test addresses and data only. No remote device or operator software.
 */
public final class CycleReplay {
    static final int[] V4 = {13,57,45,57,9,23,7,7,37,15,7,57,39,9,17,41,25,45};

    static LateReplies.Block block(int i) {
        return new LateReplies.Block(100 + 32*(i+1), (V4[i]-5)/2);
    }

    static void run(String fault, int size, int gap) throws Exception {
        GatewayLab.require(fault.matches("clean|stale|zero|repeat|short|joined|badcrc"), "case");
        int index = -1;
        for (int i=0; i<V4.length; i++) if (size==V4[i]) { index=i; break; }
        GatewayLab.require(index >= 0 && gap >= 0 && gap <= 500, "scenario");
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        EveningReplay.Observer peer = new EveningReplay.Observer();
        peer.expected = block(0).query;
        GatewayLab.init(0, peer);
        try {
            BufferedReader control = new BufferedReader(new InputStreamReader(System.in, "US-ASCII"));
            System.out.println("READY");
            for (int i=0; i<36; i++) {
                long at = CombinedReplay.sent(5500);
                peer.expected = block(i == 35 ? index : (i+1)%18).query;
                CombinedReplay.emit(at, CombinedReplay.NORMAL_MS, block(i%18).reply(3000+i));
            }
            long at = CombinedReplay.sent(5500);
            peer.expected = BridgeReplay.block(27).query;
            byte[] data = block(index).reply(fault.matches("stale|repeat") ? 3000+index : 4000);
            if (fault.matches("clean|stale")) {
                CombinedReplay.emit(at, 319, data);
            } else if (fault.matches("short|joined")) {
                int count = fault.equals("short") ? size-1 : size+1;
                byte[] batch = new byte[count];
                int offset = size == 7 && count == 6 ? 0 : 1;
                System.arraycopy(data, 0, batch, offset, count-offset);
                CombinedReplay.emit(at, 319, batch);
            } else {
                if (fault.equals("badcrc")) data[size-1] ^= 1;
                CombinedReplay.emit(at, 80, new byte[]{0});
                CombinedReplay.emit(at, 80+gap, data);
            }
            GatewayLab.require("closed".equals(control.readLine()), "first EOF");
            long next = CombinedReplay.sent(5500);
            CombinedReplay.emit(next, 319, BridgeReplay.block(27).reply(3200));
            GatewayLab.require("done".equals(control.readLine()), "final EOF");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra transmission");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 3, "arguments");
            run(args[0], Integer.parseInt(args[1]), Integer.parseInt(args[2]));
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
