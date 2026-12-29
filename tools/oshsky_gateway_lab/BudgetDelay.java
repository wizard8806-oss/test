import com.teleofis.tcpclient.Dispatcher;
import com.teleofis.tcpclient.configuration.ConfigurationManager;
import com.teleofis.tcpclient.model.DeviceList;
import com.teleofis.tcpclient.model.Model;
import com.teleofis.tcpclient.model.ModelManager;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.net.SocketTimeoutException;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.*;

/** Isolated comparison of hypothetical test-client read budgets.
 * Not a measured driver or a real modem. Only synthetic FC03 over loopback.
 */
public final class BudgetDelay {
    static final long MS = 1000000L;
    static final EveningReplay.Observer peer = new EveningReplay.Observer();
    static final class Read {
        final GatewayScope.Route route;
        final byte[] expected;
        final long start, sent;
        Read(GatewayScope.Route r, int seq) throws Exception {
            route = r;
            expected = r.block.reply(r.number * 10000 + seq);
            synchronized (peer) { // only while the test observer checks forwarding
                start = System.nanoTime();
                sent = peer.request(route.current, route.block);
            }
        }
        Future<Long> simulate(ExecutorService pool, int delay) {
            return pool.submit(() -> {
                GatewayLab.waitUntil(sent + delay * MS);
                long injected = System.nanoTime();
                route.server.writeData(expected);
                return injected;
            });
        }
        long read(int ms) throws Exception {
            long remain = start + ms * MS - System.nanoTime();
            GatewayLab.require(remain>0, "no remaining budget");
            route.current.setSoTimeout((int)((remain+MS-1)/MS));
            GatewayLab.read(route.current, expected);
            long at = System.nanoTime();
            GatewayLab.require(at-start<ms*MS, "reply outside budget");
            return at;
        }
    }
    static double since(long t, long start) {return t==0 ? -1 : (t-start)/1e6;}
    static void branch(GatewayScope.Route route, long base, int lag, int budget,
                       ExecutorService pool) throws Exception {
        boolean late = lag != 0;
        GatewayLab.waitUntil(base);
        Read first = new Read(route, 1);
        Future<Long> injected = late ? first.simulate(pool,lag) : null;
        long reply=0, closed=0, reconnect=0;
        try {
            reply=first.read(budget);
        } catch (SocketTimeoutException timeout) {
            route.current.close();
            closed=System.nanoTime();
            GatewayLab.require(closed-first.start>=budget*MS, "premature timeout");
        }
        GatewayLab.require((reply>0)==(late && lag<budget), "first verdict");
        if (closed>0) {
            GatewayLab.waitUntil(closed+10000*MS);
            reconnect=System.nanoTime();
            route.current=route.connect();
        } else Thread.sleep(15);
        Read second = new Read(route,2);
        Future<Long> secondIssued=second.simulate(pool,300);
        long valid2=second.read(1800);
        Thread.sleep(15);
        Read third = new Read(route,3);
        Future<Long> thirdIssued=third.simulate(pool,300);
        long valid3=third.read(1800);
        long injection = late ? injected.get(1,TimeUnit.SECONDS) : 0;
        GatewayLab.require(secondIssued.get(1,TimeUnit.SECONDS)<valid2 &&
                           thirdIssued.get(1,TimeUnit.SECONDS)<valid3, "control ordering");
        if (late) GatewayLab.require(closed>0 ? closed<injection && injection<reconnect :
                                    injection<reply, "injection order");
        long t=first.start;
        System.out.printf(Locale.ROOT,
            "BUDGET %d,%d,%d,%d,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f%n",
            route.number,first.expected.length,budget,(late?lag:0),
            since(first.sent,t),since(injection,t),since(reply,t),since(closed,t),
            since(reconnect,t),since(second.start,t),since(valid2,t),since(valid3,t));
    }
    static int[] delays(String scenario) {
        // Client 1 offset from client 2, followed by return delays in ms.
        switch (scenario) {
            case "short": return new int[] {145,5233,5378};
            case "edge": return new int[] {601,7503,8103};
            case "middle": return new int[] {-202,9537,9338};
            case "late": return new int[] {235,12916,13151};
            case "none": return new int[] {235,0,0};
            default: throw new IllegalArgumentException("fixture");
        }
    }
    static void run(String scenario, int budget) throws Exception {
        int[] lag = delays(scenario);
        ConfigurationManager.INSTANCE.get().serverListenType = 0;
        EmbeddedChannel uplink = new EmbeddedChannel(peer, new ChannelInboundHandlerAdapter());
        Dispatcher.INSTANCE.registerClientContext(uplink.pipeline().lastContext());
        try (GatewayScope.Route a = new GatewayScope.Route(1,uplink,new LateReplies.Block(720,26));
             GatewayScope.Route b = new GatewayScope.Route(2,uplink,new LateReplies.Block(720,4))) {
            GatewayLab.require(a.port != b.port,"repeated test port");
            Model model = new Model();
            model.setDeviceList(new DeviceList(Arrays.asList(a.device,b.device)));
            model.setStarted(true);
            ModelManager.INSTANCE.setModel(model);
            a.open(); b.open();
            Thread.sleep(250);
            a.current=a.connect(); b.current=b.connect();
            for (GatewayScope.Route r:new GatewayScope.Route[]{a,b}) {
                Read warmup = new Read(r,0);
                r.reply(r.current,warmup.expected);
            }
            long base=System.nanoTime()+100*MS;
            ExecutorService pool=Executors.newFixedThreadPool(4);
            try {
                Future<?> left=pool.submit(() -> { branch(a,base+Math.max(0,lag[0])*MS,lag[1],budget,pool);return null; });
                Future<?> right=pool.submit(() -> { branch(b,base+Math.max(0,-lag[0])*MS,lag[2],budget,pool);return null; });
                left.get(35,TimeUnit.SECONDS);
                right.get(35,TimeUnit.SECONDS);
                GatewayLab.require(GatewayLab.tx.isEmpty(),"extra request");
            } finally {pool.shutdownNow();}
        }
        System.out.println("VERIFIED");
    }
    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length==2 && args[1].matches("5000|8000|10000|15000"), "fixture");
            run(args[0],Integer.parseInt(args[1]));
            System.exit(0);
        } catch(Throwable e) {e.printStackTrace();System.exit(1);}
    }
}
