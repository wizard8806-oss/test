import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.util.ArrayList;
import java.util.List;

/** Artificial read sets behind the isolated server component, no modem. */
public final class SampleReplay {
    static final int[] START = {6100, 6200, 6300, 6100};
    static final int[][] SIZES = {
        {27,19,29,31}, {29,19,31,33}, {29,21,31,33}, {31,21,33,35}
    };

    static final class Step {
        final int i, size;
        final String action;
        final LateReplies.Block block;
        Step(int index, int length, String kind) {
            i = index;
            size = length;
            action = kind;
            block = i < 0 ? CombinedReplay.block(9) : new LateReplies.Block(START[i], (size-5)/2);
        }
        byte[] sample() {
            int[] values = new int[block.words];
            if (i == 0 || i == 3) {
                values[0] = i == 0 ? 65535 : 1;
                values[10] = 1;
            } else if (i == 1) {
                values[2] = 236;
                values[3] = 1;
            } else if (i == 2) {
                values[1] = 284;
                values[8] = action.equals("mirror") ? 65530 : 0;
                values[9] = 27401;
                values[11] = action.equals("quality") ? 0 : 2;
            }
            if (action.equals("duplicate") || action.equals("cancel") && i == 1) {
                // Exact copy of the first attempt's pressure, with a valid CRC.
                values = new int[]{0,0,299,1,0,0,0};
            }
            byte[] data = new byte[3 + values.length*2];
            data[0]=1; data[1]=3; data[2]=(byte)(2*values.length);
            for (int j=0; j<values.length; j++) {
                data[3+2*j]=(byte)(values[j]>>>8);
                data[4+2*j]=(byte)values[j];
            }
            return GatewayLab.crc(data);
        }
        void deliver(long tx) throws Exception {
            byte[] data = sample();
            if (action.equals("cancel")) {
                byte[] joined = new byte[data.length+1];
                System.arraycopy(data,0,joined,1,data.length);
                GatewayLab.gateway.writeData(joined);
            } else if (action.equals("ordinary")) {
                CombinedReplay.emit(tx, 120, CombinedReplay.block(1).reply(1000));
            } else {
                if (action.equals("zero")) CombinedReplay.emit(tx, 80, new byte[]{0});
                CombinedReplay.emit(tx, 319, data);
                if (action.equals("extra"))
                    CombinedReplay.emit(tx, 520, CombinedReplay.block(1).reply(1000));
            }
        }
    }

    static void trial(int broken, String kind, int index) throws Exception {
        GatewayLab.require(0 <= broken && broken <= 4 && 0 <= index && index < 4, "schedule");
        GatewayLab.require(kind.matches("good|zero|ordinary|extra|duplicate|forget|quality|mirror"), "case");
        boolean stale = kind.matches("duplicate|forget");
        GatewayLab.require(!stale || broken == 2 && index == 1, "duplicate pressure");
        List<Step> steps = new ArrayList<>();
        steps.add(new Step(-1, 37, "cancel"));
        for (int i=0; i<broken; i++)
            steps.add(new Step(i, SIZES[0][i], i+1 == broken ? "cancel" : "good"));
        int plan = kind.equals("forget") ? 0 : broken;
        for (int i=0; broken < 4 && i<4; i++) {
            String action = i == index ? (stale ? "duplicate" : kind) : "good";
            steps.add(new Step(i,SIZES[plan][i],action));
            if (action.matches("ordinary|extra") || action.equals("duplicate") && plan == 2)
                break;
        }
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        EveningReplay.Observer peer = new EveningReplay.Observer();
        peer.expected = steps.get(0).block.query;
        GatewayLab.init(0, peer);
        try {
            System.out.println("READY");
            for (int i=0; i<steps.size(); i++) {
                long tx = CombinedReplay.sent(7100);
                if (i+1 < steps.size()) peer.expected = steps.get(i+1).block.query;
                steps.get(i).deliver(tx);
            }
            BufferedReader in = new BufferedReader(new InputStreamReader(System.in, "US-ASCII"));
            GatewayLab.require("done".equals(in.readLine()), "missing result");
            GatewayLab.require(GatewayLab.tx.isEmpty(), "extra transmission");
            System.out.println("DONE");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }
    public static void main(String[] args) {
        try {
            trial(Integer.parseInt(args[0]), args[1], Integer.parseInt(args[2]));
            System.exit(0);
        } catch (Throwable error) {
            error.printStackTrace();
            System.exit(1);
        }
    }
}
