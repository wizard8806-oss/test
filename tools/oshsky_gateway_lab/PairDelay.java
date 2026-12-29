import com.teleofis.tcpclient.Dispatcher;
import com.teleofis.tcpclient.configuration.ConfigurationManager;
import com.teleofis.tcpclient.model.DeviceList;
import com.teleofis.tcpclient.model.Model;
import com.teleofis.tcpclient.model.ModelManager;
import io.netty.channel.ChannelInboundHandlerAdapter;
import io.netty.channel.embedded.EmbeddedChannel;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.*;

/** Two synthetic FC03 clients in one Gateway 2.9.1 server instance.
 * Only in a fresh loopback namespace. Uses neither real modems nor MasterOPC.
 * The simulated response delay is external to the stock server component.
 */
public final class PairDelay {
    static final long MS = 1000000L;
    static final int ORDINARY = 300;
    static final EveningReplay.Observer peer = new EveningReplay.Observer();
    static final class Read {
        final GatewayScope.Route route;
        final long started, forwarded;
        final int index;
        Read(GatewayScope.Route r, int seq) throws Exception {
            route = r;
            index = seq;
            // The fixture's observer has one expectation. Serialise only from
            // FC03 submission to its observation, NEVER during the reply wait.
            synchronized(peer) {
                started = System.nanoTime();
                forwarded = peer.request(route.current, route.block);
            }
        }
        void finish(String action, int delay) throws Exception {
            byte[] frame = route.block.reply(route.number * 10000 + index);
            GatewayLab.waitUntil(forwarded + delay * MS);
            long supplied = System.nanoTime();
            if (action.equals("close")) {
                // Explicit closure by this simulator, not an inferred driver timeout.
                route.current.close();
            } else {
                route.reply(route.current, frame);
            }
            long done = System.nanoTime();
            System.out.printf(Locale.ROOT, "ROW %d,%d,%s,%d,%d,%.3f,%.3f,%.3f,%.3f,%.3f%n",
                route.number,index,action,frame.length,delay,GatewayLab.ms(started),
                (forwarded-started)/1e6,(supplied-forwarded)/1e6,(done-supplied)/1e6,GatewayLab.ms(done));
        }
    }
    static void branch(GatewayScope.Route route, long base, String fault) throws Exception {
        boolean lag = fault.equals("lag");
        boolean close = fault.equals("close");
        int extra = route.number == 1 ? 12916 : 13151;
        // Offset the requests by 235 ms. If both are delayed, their scheduled
        // arrival times coincide. Normal responses have a 300 ms simulated RTT.
        GatewayLab.waitUntil(base+(route.number == 1 ? 235*MS : 0));
        if (lag || close) {
            Read initial = new Read(route, 1);
            if (close) {
                initial.finish("close", 5000);
                long mark = System.nanoTime();
                GatewayLab.waitUntil(initial.forwarded+extra*MS);
                route.server.writeData(route.block.reply(route.number*10000+1));
                System.out.printf(Locale.ROOT, "LATE %d,%.3f%n", route.number,GatewayLab.ms(System.nanoTime()));
                GatewayLab.waitUntil(mark+10000*MS);
                route.current = route.connect();
            } else {
                initial.finish("lag", extra);
            }
            for (int seq=2; seq<=3; seq++) {
                Thread.sleep(15);
                new Read(route, seq).finish("recovered", ORDINARY);
            }
        } else {
            for (int seq=1; seq<=51; seq++) {
                if (seq>1) Thread.sleep(15);
                new Read(route, seq).finish("control", ORDINARY);
            }
        }
    }
    static void run(String scenario) throws Exception {
        // Same fixed policy in every run, as in the keep-first laboratory fixture.
        ConfigurationManager.INSTANCE.get().serverListenType = 0;
        EmbeddedChannel uplink = new EmbeddedChannel(peer, new ChannelInboundHandlerAdapter());
        Dispatcher.INSTANCE.registerClientContext(uplink.pipeline().lastContext());
        try (GatewayScope.Route a = new GatewayScope.Route(1, uplink,new LateReplies.Block(720,26));
             GatewayScope.Route b = new GatewayScope.Route(2, uplink,new LateReplies.Block(720,4))) {
            GatewayLab.require(a.port != b.port, "repeated test port");
            Model model = new Model();
            model.setDeviceList(new DeviceList(Arrays.asList(a.device, b.device)));
            model.setStarted(true);
            ModelManager.INSTANCE.setModel(model);
            a.open();
            b.open();
            Thread.sleep(250);
            a.current = a.connect();
            b.current = b.connect();
            GatewayLab.start = System.nanoTime();
            new Read(a,0).finish("warmup",ORDINARY);
            new Read(b,0).finish("warmup",ORDINARY);
            long base = System.nanoTime()+100*MS;
            String[] choices = scenario.split("-");
            ExecutorService pool = Executors.newFixedThreadPool(2);
            try {
                Future<?> left = pool.submit(() -> { branch(a,base,choices[0]); return null; });
                Future<?> right = pool.submit(() -> { branch(b,base,choices[1]); return null; });
                left.get(30,TimeUnit.SECONDS);
                right.get(30,TimeUnit.SECONDS);
                GatewayLab.require(GatewayLab.tx.isEmpty(),"extra request");
            } finally {pool.shutdownNow();}
        }
        System.out.println("VERIFIED "+scenario);
    }
    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length==1 && args[0].matches("ok-ok|lag-ok|ok-lag|lag-lag|close-ok|ok-close|close-close"),"unexpected fixture");
            run(args[0]);
            System.exit(0);
        } catch(Throwable e) {e.printStackTrace();System.exit(1);}
    }
}
