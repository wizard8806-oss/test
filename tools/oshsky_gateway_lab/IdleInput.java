import java.net.Socket;
import java.util.Arrays;
import java.util.concurrent.TimeUnit;

/** Offline Gateway component. Use in a clean private directory, one JVM per
 *  case. Five synthetic octets, no device client, no real sockets or station data. */
public final class IdleInput {
    static void check(boolean condition, String reason) {
        GatewayLab.require(condition, reason);
    }

    static void run(String state, int mode, int octet) throws Exception {
        check(state.matches("empty|eof|idle|retained|failed"), "state");
        check(mode == 0 || mode == 1, "policy");
        check(octet == 0 || octet == 89, "test value");
        GatewayLab.MemoryPort.install();
        GatewayLab.init(mode);
        boolean absent = state.equals("empty");
        boolean eof = state.equals("eof");
        boolean idle = state.equals("idle");
        boolean failed = state.equals("failed");
        boolean occupied = idle || state.equals("retained");
        try (ReleaseMemory.Peer peer = new ReleaseMemory.Peer(!eof)) {
            if (!absent) {
                GatewayLab.gateway.connectClient(peer);
                check(GatewayLab.forwarded(1500) > 0, "initial request");
                GatewayLab.gateway.writeData(GatewayLab.early);
                check(Arrays.equals(peer.received.toByteArray(), GatewayLab.early), "initial response");
                peer.received.reset();
                if (!idle) {
                    peer.stop.countDown();
                    check(peer.ended.await(2, TimeUnit.SECONDS), "reader did not finish");
                    Thread.sleep(150);
                    check(peer.isClosed() == eof, "unexpected initial closure");
                }
                peer.failWrite = failed;
            }
            byte[] incoming = new byte[5];
            Arrays.fill(incoming, (byte)octet);
            for (byte item : incoming) GatewayLab.gateway.writeData(new byte[]{item});
            check(GatewayLab.forwarded(120) == 0, "unsolicited uplink");
            check(Arrays.equals(peer.received.toByteArray(), occupied ? incoming : new byte[0]),
                  "old client delivery");
            check(peer.failedWrites == (failed ? 1 : 0), "number of failed writes");
            // On admission, the next read must return precisely the fresh reply
            // including its CRC, with no bytes from the idle period at either end.
            boolean admitted;
            try (Socket next = GatewayLab.client()) {
                try { GatewayLab.send(next); }
                catch (java.net.SocketException e) { /* refusal may precede write */ }
                admitted = GatewayLab.forwarded(700) > 0;
                check(admitted == (!occupied || mode == 1), "admission");
                if (admitted) {
                    byte[] answer = GatewayLab.answer(5201);
                    GatewayLab.gateway.writeData(answer);
                    GatewayLab.read(next, answer);
                    check(!GatewayLab.closed(next), "closed or extra bytes");
                } else {
                    check(GatewayLab.closed(next), "unconfirmed refusal");
                }
                check(GatewayLab.tx.isEmpty(), "extra forward");
            }
            System.out.printf("IDLE %s,%d,%d,%d,%d,%s%n",state,mode,octet,
                    peer.received.size(),peer.failedWrites,admitted ? "fresh" : "busy");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            check(args.length == 3, "arguments");
            run(args[0], Integer.parseInt(args[1]), Integer.parseInt(args[2]));
            System.exit(0);
        } catch (Exception e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
