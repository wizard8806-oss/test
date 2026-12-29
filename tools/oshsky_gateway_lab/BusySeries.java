import java.util.Arrays;
import java.util.concurrent.TimeUnit;

/** Transport only. Artificial byte counts, no replay of station data or timing.
 *  Run once per JVM. Both socket factories use GatewayLab's in-memory pipes.
 */
public final class BusySeries {
    static void run(String ending, int value) throws Exception {
        GatewayLab.require(ending.matches("eof|failed|delivered"), "ending");
        GatewayLab.require(value == 0 || value == 89, "test byte");
        GatewayLab.MemoryPort.install();
        GatewayLab.init(0);
        boolean eof = ending.equals("eof");
        try (ReleaseMemory.Peer old = new ReleaseMemory.Peer(!eof)) {
            GatewayLab.gateway.connectClient(old);
            GatewayLab.require(GatewayLab.forwarded(1500) > 0, "first request");
            byte[] chunk = new byte[45];
            Arrays.fill(chunk, (byte) 89);
            GatewayLab.gateway.writeData(chunk);
            GatewayLab.require(Arrays.equals(old.received.toByteArray(), chunk), "first output");
            old.stop.countDown();
            GatewayLab.require(old.ended.await(2, TimeUnit.SECONDS), "input transition");
            if (eof) {
                long limit = System.nanoTime() + TimeUnit.SECONDS.toNanos(1);
                while (!old.isClosed() && System.nanoTime() < limit) Thread.sleep(1);
                GatewayLab.require(old.isClosed() && ReleaseMemory.retry(3100), "EOF retry");
                System.out.println("BUSY eof refused=0 first=accepted");
                return;
            }
            Thread.sleep(120);
            for (int i = 0; i < 68; i++) {
                GatewayLab.require(!ReleaseMemory.retry(3100 + i), "unexpected admission " + i);
            }
            boolean failed = ending.equals("failed");
            old.failWrite = failed;
            GatewayLab.gateway.writeData(new byte[]{(byte) value});
            GatewayLab.require(old.failedWrites == (failed ? 1 : 0), "write result");
            GatewayLab.require(old.received.size() == (failed ? 45 : 46), "delivered bytes");
            GatewayLab.require(old.isClosed() == failed, "old client state");
            boolean admitted = ReleaseMemory.retry(3200);
            GatewayLab.require(admitted == failed, "retry after byte");
            System.out.println("BUSY " + ending + " byte=" + value
                    + " refused=68 admittedAfterByte=" + admitted);
        }
    }

    public static void main(String[] args) {
        try {
            run(args[0], Integer.parseInt(args[1]));
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
