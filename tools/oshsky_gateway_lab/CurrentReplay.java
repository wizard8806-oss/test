import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.*;
import java.net.http.WebSocket;
import java.nio.channels.SocketChannel;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;
import m2m24cloud.gateway.bridge.BridgeService;
import m2m24cloud.gateway.bridge.LocalDeviceServer;
import m2m24cloud.gateway.config.AppConfig;
import m2m24cloud.gateway.model.AppState;
import m2m24cloud.gateway.websocket.GatewayWsController;
import m2m24cloud.gateway.websocket.dto.*;

/** Independent 3.0.1 adapter for the ShortReplay schedule. No 2.9.1 dependencies.
 * The remote end of the bridge is a queue. Never start the product or an uplink.
 */
public final class CurrentReplay extends GatewayWsController {
    static final String JAR = "9b74111a4f06fa93c9e9e23ab95b1b3f2f89e2f4cacae08666ebef34cb6d6cce";
    static final InetAddress LOOP = InetAddress.getLoopbackAddress();
    static final byte[] NEXT = request(132, 4);
    final BlockingQueue<byte[]> forwarded = new LinkedBlockingQueue<>();
    final int port;
    final LocalDeviceServer server;

    static void check(boolean ok, String reason) {
        if (!ok) throw new IllegalStateException(reason);
    }
    CurrentReplay(int port, int policy, AppState state, AppConfig config) {
        super(new ObjectMapper(), new Listener() {
            public void onLog(String message) {}
            public void onConnected() { throw new AssertionError(); }
            public void onDisconnected(int status, String reason) {}
            public void onError(Throwable t) { throw new AssertionError(t); }
        }, state, new BridgeService(state, config), config);
        this.port = port;
        DeviceDTO d = new DeviceDTO();
        d.setDeviceId(1);
        d.setName("lab");
        d.setEnabled(true);
        d.setStatus(1);
        d.setExternalPort(port);
        d.setComChannelType(ComChannelType.MAIN1);
        server = new LocalDeviceServer(d, policy, this);
    }
    @Override public void connect(String url, String group, String secret) {
        throw new AssertionError("no uplink");
    }
    @Override public CompletableFuture<WebSocket> send(GatewayMessage msg) {
        forwarded.add(((byte[])msg.payload().get("rawData")).clone());
        return CompletableFuture.completedFuture(null);
    }
    static byte[] crc(byte[] input) {
        int c = 0xffff;
        for (byte b : input) {
            c ^= b & 255;
            for (int n=0; n<8; n++) c = (c>>>1) ^ ((c&1)==0 ? 0 : 0xa001);
        }
        byte[] out = Arrays.copyOf(input, input.length+2);
        out[input.length] = (byte)c;
        out[input.length+1] = (byte)(c>>>8);
        return out;
    }
    static byte[] request(int start, int words) {
        return crc(new byte[]{1,3,(byte)(start>>>8),(byte)start,0,(byte)words});
    }
    static byte[] reply(int marker) {
        byte[] b = new byte[]{1,3,8,0,0,0,0,0,0,0,0};
        for (int i=0; i<4; i++) {
            b[3+2*i]=(byte)((marker+i)>>>8);
            b[4+2*i]=(byte)(marker+i);
        }
        return crc(b);
    }
    static void read(Socket socket, byte[] data) throws IOException {
        check(Arrays.equals(socket.getInputStream().readNBytes(data.length), data), "read");
    }
    void exchange(Socket s, byte[] input, byte[] output) throws Exception {
        s.getOutputStream().write(input);
        check(Arrays.equals(input,forwarded.poll(1500,TimeUnit.MILLISECONDS)), "request");
        server.writeData(output);
    }
    boolean retry(int marker) throws Exception {
        try (Socket s = new Socket(LOOP, port)) {
            s.setSoTimeout(1200);
            try { s.getOutputStream().write(NEXT); } catch (SocketException refused) {}
            byte[] query = forwarded.poll(250, TimeUnit.MILLISECONDS);
            if (query == null) {
                try { check(s.getInputStream().read() == -1, "not closed"); }
                catch (SocketException reset) { /* server refused the client */ }
                return false;
            }
            check(Arrays.equals(query,NEXT), "mismatch");
            byte[] data = reply(marker);
            server.writeData(data);
            read(s,data);
            return true;
        }
    }
    static void waitUntil(long end) throws InterruptedException {
        long left;
        while ((left=end-System.nanoTime())>0) TimeUnit.NANOSECONDS.sleep(left);
    }
    long endpoints(int client) throws IOException {
        String a = String.format(Locale.ROOT,"0100007F:%04X",client);
        String b = String.format(Locale.ROOT,"0100007F:%04X",port);
        return Files.readAllLines(Path.of("/proc/net/tcp")).stream()
            .map(s->s.trim().split("\\s+")).filter(f-> f.length>3 && f[3].equals("01") &&
                (f[1].equals(a) && f[2].equals(b) || f[1].equals(b) && f[2].equals(a))).count();
    }
    void run(String reader, int size, int prefix, String action, int wait,
             String policy, int attempts) throws Exception {
        boolean duplicate = policy.equals("duplicate");
        check(server.connect(),"bind");
        Thread.sleep(200);
        try (Socket first = reader.equals("stream") ? new Socket(LOOP,port) :
                SocketChannel.open(new InetSocketAddress(LOOP,port)).socket()) {
            first.setSoTimeout(1200);
            first.setTcpNoDelay(true);
            int client = first.getLocalPort();
            if (duplicate) {
                exchange(first,NEXT,reply(1000));
                read(first,reply(1000));
            }
            byte[] data = new byte[size-1];
            Arrays.fill(data,(byte)0x55);
            if (prefix==1) data[0]=0;
            exchange(first,request(900,(size-5)/2),data);
            read(first,Arrays.copyOf(data,prefix));
            check(endpoints(client)==2,"missing pair");
            int left = data.length-prefix;
            long deadline = System.nanoTime()+500000000L;
            while (first.getInputStream().available()<left && System.nanoTime()<deadline)
                Thread.sleep(1);
            check(first.getInputStream().available()==left,"queue");
            if (!action.equals("close")) {
                if (action.equals("finish")) first.shutdownOutput();
                read(first,Arrays.copyOfRange(data,prefix,data.length));
                if (action.equals("finish")) check(first.getInputStream().read()==-1,"no EOF");
            }
            first.close();
            long start = System.nanoTime();
            int refusals=0;
            long elapsed=-1;
            boolean ok=false;
            for (int i=1; i<=attempts && !ok; i++) {
                waitUntil(start+(i*(long)wait-90)*1000000L);
                check(endpoints(client)==0,"established");
                waitUntil(start+i*(long)wait*1000000L);
                if (i==1) elapsed=(System.nanoTime()-start)/1000000L;
                ok = retry(duplicate ? 1000 : 3100);
                if (!ok) refusals++;
            }
            String after="-";
            if (!ok) {
                server.writeData(new byte[]{0x59});
                waitUntil(start+(attempts+1L)*wait*1000000L);
                after=retry(3200) ? "fresh" : "busy";
            }
            check(forwarded.isEmpty(),"extra request");
            System.out.printf(Locale.ROOT,"CURRENT %s,%d,%d,%d,%d,%s,%d,%d,0,%s,%s,%s,%d,%d%n",
                reader,size,data.length,prefix,left,action,wait,elapsed,
                ok ? (duplicate ? "old" : "fresh") : "busy", after,policy,attempts,refusals);
        } finally {
            server.disconnect();
        }
    }
    public static void main(String[] args) {
        try {
            check(NetworkInterface.networkInterfaces().allMatch(n->n.getName().equals("lo")),
                  "isolated loopback required");
            Path lib=Path.of(LocalDeviceServer.class.getProtectionDomain().getCodeSource().getLocation().toURI());
            check(HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                  .digest(Files.readAllBytes(lib))).equals(JAR),"version");
            int size=Integer.parseInt(args[1]), prefix=Integer.parseInt(args[2]);
            int wait=Integer.parseInt(args[4]), attempts=Integer.parseInt(args[6]);
            check(args[0].matches("stream|channel") && args[3].matches("close|read|finish") &&
                  args[5].matches("keep|replace|duplicate"),"case");
            check(size==7 && prefix==2 || (size==9 || size==41 || size==57) && prefix==1,"batch");
            check((wait==3000 || wait==10000) && (attempts==1 || attempts==12),"timing");
            int port;
            try (ServerSocket probe=new ServerSocket(0,1,LOOP)) { port=probe.getLocalPort(); }
            new CurrentReplay(port,args[5].equals("keep") ? 0 : 1,new AppState(),new AppConfig())
                .run(args[0],size,prefix,args[3],wait,args[5],attempts);
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
