import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Socket;
import java.net.SocketException;
import java.util.Arrays;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** In-memory lifecycle checks for the unmodified server component. No TCP,
 *  native OPC client, serial link, production profiles or device connections.
 *  The initial peer supplies exactly one synthetic read. Its final input
 *  condition and the outcome of a subsequent output are independent controls.
 */
public final class ReleaseMemory {
    static final class Peer extends Socket {
        final CountDownLatch stop = new CountDownLatch(1);
        final CountDownLatch ended = new CountDownLatch(1);
        final ByteArrayOutputStream received = new ByteArrayOutputStream();
        final boolean failedRead;
        volatile boolean failWrite;
        int failedWrites;

        Peer(boolean failedRead) {
            this.failedRead = failedRead;
        }

        final InputStream in = new InputStream() {
            boolean sent;
            public int read() throws IOException {
                throw new IOException("expected a bulk read");
            }
            public int read(byte[] b, int off, int len) throws IOException {
                if (!sent) {
                    sent = true;
                    System.arraycopy(GatewayLab.query, 0, b, off, GatewayLab.query.length);
                    return GatewayLab.query.length;
                }
                try {
                    if (!stop.await(10, TimeUnit.SECONDS)) throw new IOException("fixture timeout");
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IOException(e);
                }
                ended.countDown();
                if (failedRead) throw new SocketException("simulated read failure");
                return -1;
            }
        };
        final OutputStream out = new OutputStream() {
            public void write(int b) throws IOException {
                if (failWrite) {
                    failedWrites++;
                    throw new SocketException("simulated output failure");
                }
                received.write(b);
            }
        };
        public InputStream getInputStream() throws IOException {
            if (isClosed()) throw new SocketException("test client closed");
            return in;
        }
        public OutputStream getOutputStream() throws IOException {
            if (isClosed()) throw new SocketException("test client closed");
            return out;
        }
        public void close() throws IOException {
            super.close();
            stop.countDown();
        }
    }

    static boolean retry(int marker) throws Exception {
        try (Socket s = GatewayLab.client()) {
            try {
                GatewayLab.send(s);
            } catch (SocketException e) {
                // The listener may have closed a refused client before send.
            }
            if (GatewayLab.forwarded(350) <= 0) {
                GatewayLab.require(GatewayLab.closed(s), "no definite refusal");
                return false;
            }
            byte[] response = GatewayLab.answer(marker);
            GatewayLab.gateway.writeData(response);
            GatewayLab.read(s, response);
            return true;
        }
    }

    static void run(String kind, int mode, int leading) throws Exception {
        GatewayLab.require(kind.matches("eof|error|live|delivered"), "case");
        GatewayLab.require(mode == 0 || mode == 1, "policy");
        GatewayLab.require(leading == 0 || leading == 89, "prefix");
        GatewayLab.MemoryPort.install();
        GatewayLab.init(mode);
        boolean live = kind.equals("live");
        boolean error = kind.equals("error");
        try (Peer initial = new Peer(error || kind.equals("delivered"))) {
            GatewayLab.gateway.connectClient(initial);
            GatewayLab.require(GatewayLab.forwarded(1500) > 0, "missing first read");
            byte[] first = {(byte)leading};
            GatewayLab.gateway.writeData(first);
            GatewayLab.require(Arrays.equals(initial.received.toByteArray(), first), "first delivery");
            if (!live) {
                initial.stop.countDown();
                GatewayLab.require(initial.ended.await(2, TimeUnit.SECONDS), "no input transition");
            }
            if (kind.equals("eof")) {
                long limit = System.nanoTime() + 1000000000L;
                while (!initial.isClosed() && System.nanoTime() < limit) Thread.sleep(1);
            }
            Thread.sleep(120);
            boolean closed = initial.isClosed();
            GatewayLab.require(closed == kind.equals("eof"), "unexpected initial close");
            boolean firstTry = retry(3100);
            GatewayLab.require(firstTry == (mode == 1 || closed), "first retry");
            String second = "-", last = "-";
            if (!firstTry) {
                initial.failWrite = error;
                GatewayLab.gateway.writeData(new byte[]{89});
                GatewayLab.require(initial.failedWrites == (error ? 1 : 0), "output control");
                GatewayLab.require(initial.isClosed() == error, "close after output");
                boolean ok = retry(3200);
                GatewayLab.require(ok == error, "second retry");
                second = ok ? "fresh" : "busy";
                if (!ok) {
                    GatewayLab.require(initial.received.size() == 2, "second delivery");
                    initial.failWrite = true;
                    GatewayLab.gateway.writeData(new byte[]{89});
                    GatewayLab.require(initial.isClosed() && initial.failedWrites == 1,
                                       "output failure did not release");
                    GatewayLab.require(retry(3300), "no recovery");
                    last = "fresh";
                }
            }
            GatewayLab.require(initial.isClosed() && GatewayLab.tx.isEmpty(), "cleanup");
            System.out.printf("MEMORY %s,%d,%d,%b,%s,%s,%s,%d%n", kind,mode,leading,closed,
                    firstTry ? "fresh" : "busy",second,last,initial.failedWrites);
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 3, "arguments");
            run(args[0], Integer.parseInt(args[1]), Integer.parseInt(args[2]));
            System.exit(0);
        } catch (Throwable e) {
            e.printStackTrace();
            System.exit(1);
        }
    }
}
