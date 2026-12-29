import java.io.BufferedReader;
import java.io.InputStreamReader;

/** One cancelled synthetic read and one guarded read on a different channel.
 *  Uses only the isolated loopback fixture and an in-memory upstream peer.
 */
public final class DrainReplay {
    static void trial(int position, int old, int fresh, boolean different) throws Exception {
        GatewayLab.require(position == 8 || position == 1 || position == 9 || position == 2,
                           "position");
        GatewayLab.require(old == -1 || (old >= 2900 && old <= 4250), "old time");
        GatewayLab.require(fresh == -1 || (fresh >= 120 && fresh <= 600), "fresh time");
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        LateReplies.Block first = CombinedReplay.block(position);
        LateReplies.Block next = CombinedReplay.block(1);
        LateReplies.Block prior = different ? first : next;
        GatewayLab.require(!different || position == 9, "different-size control");
        EveningReplay.Observer peer = new EveningReplay.Observer();
        peer.expected = first.query;
        GatewayLab.init(0, peer);
        try {
            BufferedReader control = new BufferedReader(new InputStreamReader(System.in, "US-ASCII"));
            System.out.println("READY");
            CombinedReplay.sent(3000);
            byte[] body = first.reply(1700);
            byte[] joined = new byte[body.length + 1];
            System.arraycopy(body, 0, joined, 1, body.length);
            peer.expected = next.query;
            GatewayLab.gateway.writeData(joined);
            GatewayLab.require("closed".equals(control.readLine()), "missing EOF confirmation");
            long start = System.nanoTime();
            if (old >= 0 && old < 3200)
                CombinedReplay.emit(start, old, prior.reply(1000));
            long tx = CombinedReplay.sent(5500);
            long elapsed = (tx-start)/1000000L;
            GatewayLab.require(elapsed >= 3175 && elapsed < 3240, "request timing");
            boolean later = old >= 3200;
            if (later && (fresh < 0 || old < elapsed + fresh))
                CombinedReplay.emit(start, old, prior.reply(1000));
            if (fresh >= 0)
                CombinedReplay.emit(tx, fresh, next.reply(3000));
            if (later && fresh >= 0 && old >= elapsed + fresh)
                CombinedReplay.emit(start, old, prior.reply(1000));
            GatewayLab.require("done".equals(control.readLine()), "missing end");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra transmission");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 4 && args[3].matches("cycle|different"), "arguments");
            trial(Integer.parseInt(args[0]), Integer.parseInt(args[1]), Integer.parseInt(args[2]),
                  args[3].equals("different"));
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
