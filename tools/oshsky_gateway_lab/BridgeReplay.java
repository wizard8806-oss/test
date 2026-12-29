import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.Arrays;

/** Synthetic read peer for bridge_client, one process per isolated trial.
 *  Observe actual uplink forwarding, not just acceptance of a TCP connection.
 */
public final class BridgeReplay {
    static LateReplies.Block block(int bytes) {
        return new LateReplies.Block(132, (bytes - 5) / 2);
    }

    static void run(String fault, int size, int gap, String follow) throws Exception {
        GatewayLab.require(Arrays.asList(7,9,13,15,37,41,45,57).contains(size), "size");
        GatewayLab.require(gap >= 0 && gap <= 900, "gap");
        GatewayLab.require(fault.matches("short|zero|badcrc|normal|lone|double|abort|old|joined|drop|corrupt|repeat|trailing"), "fault");
        GatewayLab.require(follow.matches("none|fresh|before|after|same|wrong|direct"), "follow");
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        EveningReplay.Observer peer = new EveningReplay.Observer();
        LateReplies.Block initial = block(size);
        LateReplies.Block next = block(follow.equals("same") ? size : 27);
        peer.expected = initial.query;
        GatewayLab.init(0, peer);
        try {
            BufferedReader control = new BufferedReader(new InputStreamReader(System.in, "US-ASCII"));
            System.out.println("READY");
            CombinedReplay.sent(3000);
            peer.expected = next.query;
            byte[] body = initial.reply(fault.matches("old|repeat") ? 1000 : 3000);
            if (fault.equals("short") || fault.equals("abort")) {
                // Only the batch lengths and, except for 6/7, first zero are known.
                byte[] shortBatch = Arrays.copyOf(body, size - 1);
                if (size != 7) {
                    System.arraycopy(body, 0, shortBatch, 1, size - 2);
                    shortBatch[0] = 0;
                }
                GatewayLab.gateway.writeData(shortBatch);
            } else if (fault.matches("joined|drop|corrupt|repeat|trailing")) {
                byte[] extra = new byte[size + 1];
                System.arraycopy(body, 0, extra, fault.equals("trailing") ? 0 : 1, size);
                if (fault.equals("corrupt")) extra[extra.length - 1] ^= 1;
                GatewayLab.gateway.writeData(extra);
            } else if (fault.equals("normal")) {
                GatewayLab.gateway.writeData(body);
            } else {
                GatewayLab.gateway.writeData(new byte[]{0});
                if (fault.equals("badcrc")) body[body.length-1] ^= 1;
                if (!fault.equals("lone")) CombinedReplay.emit(System.nanoTime(), gap, body);
                if (fault.equals("double"))
                    CombinedReplay.emit(System.nanoTime(), 100, initial.reply(1000));
            }
            GatewayLab.require("closed".equals(control.readLine()), "end of first exchange");
            if (!follow.equals("none")) {
                long tx = GatewayLab.forwarded(13000);
                if (tx > 0) {
                    System.out.println("FORWARDED");
                    if (follow.equals("before") || follow.equals("wrong") || follow.equals("same"))
                        CombinedReplay.emit(tx, 100, initial.reply(1000));
                    if (!follow.equals("wrong") && !follow.equals("same"))
                        CombinedReplay.emit(tx, 255, next.reply(3200));
                    if (follow.equals("after"))
                        CombinedReplay.emit(tx, 365, initial.reply(1000));
                } else {
                    GatewayLab.require(follow.equals("direct"), "missing retry");
                    System.out.println("NOT_FORWARDED");
                }
            }
            GatewayLab.require("done".equals(control.readLine()), "end of trial");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra query");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 4, "arguments");
            run(args[0], Integer.parseInt(args[1]), Integer.parseInt(args[2]), args[3]);
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
