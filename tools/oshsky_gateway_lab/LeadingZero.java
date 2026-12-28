import java.util.Arrays;
import java.util.Locale;

/** One FC03 test per isolated process. The subject is the client's parser,
 *  so the fixture never filters bytes or claims that a tag was published. */
public final class LeadingZero {
    private static final LateReplies.Block BLOCK = LateReplies.FOUR;
    // Paired request-to-first and inter-fragment times. Always use the same
    // synthetic four-word frame, even when the original request size differed.
    private static int firstDelay(int gap) {
        switch (gap) {
            case 40:  return 62; // fast control
            case 82:  return 274;
            case 90:  return 265;
            case 236: return 109;
            case 250: return 62;
            case 267: return 84;
            case 282: return 78;
            case 312: return 78;
            default: throw new IllegalArgumentException("unexpected gap");
        }
    }

    private static LateReplies.Request request(int seconds) throws Exception {
        LateReplies.Request r = LateReplies.request(seconds);
        GatewayLab.require(r.block == BLOCK, "expected only the four-word laboratory query");
        return r;
    }

    private static void emit(LateReplies.Request r, int ms, byte[] bytes, String label) throws Exception {
        GatewayLab.waitUntil(r.at + ms * 1000000L);
        GatewayLab.require(LateReplies.forwarded.isEmpty(), "another query arrived before this fragment");
        LateReplies.emit(r, ms, bytes, label);
    }

    private static void challenge(LateReplies.Request r, String kind, int first, int gap) throws Exception {
        // The marker 3072 (0x0C00) contains a zero which must survive intact.
        byte[] frame = BLOCK.reply(3072);
        switch (kind) {
            case "clean":
                emit(r, first + gap, frame, kind);
                return;
            case "joined":
                byte[] joined = new byte[frame.length + 1];
                System.arraycopy(frame, 0, joined, 1, frame.length);
                emit(r, first + gap, joined, kind);
                return;
            case "split":
                emit(r, first, Arrays.copyOf(frame, 1), "real-first-byte");
                emit(r, first + gap, Arrays.copyOfRange(frame, 1, frame.length), "rest");
                return;
            case "only":
                emit(r, first, new byte[]{0}, kind);
                return;
            case "lead":
                break;
            case "replaced":
                frame = Arrays.copyOfRange(frame, 1, frame.length);
                break;
            case "badcrc":
                frame[frame.length - 1] ^= 1;
                break;
            case "wrongid":
            case "wrongfn":
            case "wronglen":
                if (kind.equals("wrongid")) frame[0] = 2;
                if (kind.equals("wrongfn")) frame[1] = 4;
                if (kind.equals("wronglen")) frame[2] = 6;
                frame = GatewayLab.crc(Arrays.copyOf(frame, frame.length - 2));
                break;
            default:
                throw new IllegalArgumentException("unknown case");
        }
        emit(r, first, new byte[]{0}, "zero");
        emit(r, first + gap, frame, kind);
    }

    static void run(String[] args) throws Exception {
        GatewayLab.require(args.length == 2 &&
                args[0].matches("clean|joined|split|only|lead|replaced|badcrc|wrongid|wrongfn|wronglen") &&
                args[1].matches("[1-9][0-9]{1,2}"), "expected test case and gap in ms");
        int gap = Integer.parseInt(args[1]);
        int first = firstDelay(gap);
        GatewayLab.stock();
        GatewayLab.port = LateReplies.LAB_PORT;
        GatewayLab.init(0, new LateReplies.Observe());
        try {
            GatewayLab.start = System.nanoTime();
            System.out.println("READY " + args[0] + " " + args[1]);
            emit(request(90), 270, BLOCK.reply(3000), "baseline");
            LateReplies.Request r = request(35);
            challenge(r, args[0], first, gap);
            for (int marker : new int[]{3100, 3200}) {
                LateReplies.Request next = request(35);
                System.out.printf(Locale.ROOT, "NEXT after_challenge_ms=%.3f%n", (next.at - r.at) / 1e6);
                emit(next, 270, BLOCK.reply(marker), "check-" + marker);
            }
            Thread.sleep(500);
            System.out.println("END transmissions only; inspect client Rx, values, times and quality");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try { run(args); System.exit(0); }
        catch (Throwable e) { e.printStackTrace(); System.exit(1); }
    }
}
