import io.netty.buffer.ByteBuf;
import io.netty.channel.ChannelHandlerContext;
import io.netty.channel.ChannelOutboundHandlerAdapter;
import io.netty.channel.ChannelPromise;
import io.netty.util.ReferenceCountUtil;
import java.net.Socket;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.FutureTask;
import java.util.concurrent.TimeUnit;

/** Offline driver fixture for read-only Late_V4 or Late_V4_31 with the same 18 blocks.
 *  Nothing is connected to a physical device. The only upstream is memory.
 *  One baseline cycle, one challenge, two observed control requests at most.
 */
public final class NativeWindow {
    static final int[][] MAP = {
        {720,4},{2100,26},{2132,20},{2180,26},{2206,2},{2300,9},
        {2329,1},{2360,1},{2498,16},{2550,5},{2669,1},{2800,26},
        {2840,17},{2884,2},{3120,6},{3610,18},{3640,10},{3780,20}
    };
    static final LateReplies.Block[] BLOCKS = new LateReplies.Block[MAP.length];
    static {
        for (int i=0; i<MAP.length; i++)
            BLOCKS[i] = new LateReplies.Block(MAP[i][0], MAP[i][1]);
    }
    static final class Observe extends ChannelOutboundHandlerAdapter {
        public void write(ChannelHandlerContext ctx, Object msg, ChannelPromise done) {
            try {
                ByteBuf packet = (ByteBuf)msg;
                LateReplies.Block found = null;
                if (packet.readableBytes() == 22) {
                    byte[] data = new byte[8];
                    packet.getBytes(packet.readerIndex()+11, data);
                    for (LateReplies.Block b : BLOCKS)
                        if (Arrays.equals(data, b.query)) found = b;
                }
                LateReplies.forwarded.add(new LateReplies.Request(found));
                done.setSuccess();
            } finally {
                ReferenceCountUtil.release(msg);
            }
        }
    }

    static byte[] challenge(String kind, int pos) {
        byte[] normal = BLOCKS[pos].reply(kind.equals("old") ? 1000+pos : 2000);
        if (kind.equals("clean") || kind.equals("old")) return normal;
        if (kind.equals("trail")) return Arrays.copyOf(normal, normal.length+1);
        int length = normal.length + (kind.equals("short") ? -1 : 1);
        int offset = length == 6 ? 0 : 1;
        byte[] data = new byte[length];
        System.arraycopy(normal, 0, data, offset, length-offset);
        if (kind.equals("crc")) data[length-1] ^= 1;
        return data;
    }

    static void serve(String kind, int pos, int gap) throws Exception {
        // Refuse a different native grouping, starting order or function.
        for (int i=0; i<BLOCKS.length+pos; i++) {
            LateReplies.Request req = LateReplies.request(i == 0 ? 90 : 15);
            GatewayLab.require(req.block == BLOCKS[i%18], "profile differs");
            LateReplies.emit(req, 319, req.block.reply(1000+i), "baseline");
        }
        LateReplies.Request r = LateReplies.request(15);
        GatewayLab.require(r.block == BLOCKS[pos], "wrong challenge");
        byte[] data = challenge(kind, pos);
        if (kind.equals("split")) {
            LateReplies.emit(r, 80, new byte[]{0}, "zero");
            GatewayLab.waitUntil(r.at + (80L + gap)*1000000L);
            GatewayLab.require(LateReplies.forwarded.isEmpty(), "overlap before second part");
            LateReplies.emit(r, 80+gap, Arrays.copyOfRange(data, 1, data.length), "rest");
        } else {
            LateReplies.emit(r, 319, data, kind);
        }
        for (int i=0; i<2; i++) {
            LateReplies.Request next = LateReplies.forwarded.poll(35, TimeUnit.SECONDS);
            if (next == null) {
                System.out.println("NO_FORWARD_WITHIN_35S check server and driver logs");
                return;
            }
            GatewayLab.require(next.block != null, "unknown request");
            int n = Arrays.asList(BLOCKS).indexOf(next.block);
            System.out.printf(Locale.ROOT, "NEXT position=%d elapsed_ms=%.3f%n",
                              n+1, (next.at-r.at)/1e6);
            LateReplies.emit(next, 319, next.block.reply(3100+i*100), "control");
        }
        Thread.sleep(120);
        System.out.println("END compare the actual driver receive log and tag quality");
    }

    static void rehearse(String kind, int pos) throws Exception {
        // Synthetic transport check. This consumer knows the injected sizes.
        try (Socket old = GatewayLab.client()) {
            for (int i=0; i<18+pos; i++) {
                if (i==18) Thread.sleep(1051);
                LateReplies.Block b = BLOCKS[i%18];
                LateReplies.send(old,b);
                GatewayLab.read(old,b.reply(1000+i));
            }
            if (pos==0) Thread.sleep(1051);
            LateReplies.send(old,BLOCKS[pos]);
            GatewayLab.read(old,challenge(kind, pos));
            old.shutdownOutput();
            GatewayLab.require(old.getInputStream().read()==-1, "no EOF");
        }
        Thread.sleep(3000);
        try (Socket next=GatewayLab.client()) {
            for (int i=0; i<2; i++) {
                LateReplies.send(next,BLOCKS[i]);
                GatewayLab.read(next,BLOCKS[i].reply(3100+i*100));
            }
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length==4 && args[0].matches("listen|rehearse") &&
                    args[1].matches("clean|old|short|joined|split|trail|crc"), "fixture");
            String kind = args[1];
            int pos = Integer.parseInt(args[2])-1, gap = Integer.parseInt(args[3]);
            GatewayLab.require(pos>=0 && pos<18 &&
                    (kind.equals("split") ? gap>=78 && gap<=312 : gap==0), "case");
            GatewayLab.stock();
            boolean listen = args[0].equals("listen");
            if (listen) GatewayLab.port = LateReplies.LAB_PORT;
            GatewayLab.init(0, new Observe());
            try {
                GatewayLab.start=System.nanoTime();
                FutureTask<Void> client = new FutureTask<>(() -> { rehearse(kind, pos); return null; });
                if (!listen) new Thread(client, "synthetic-reader").start();
                System.out.println("READY " + args[0]);
                serve(kind, pos, gap);
                if (!listen) {
                    client.get(3, TimeUnit.SECONDS);
                    GatewayLab.require(LateReplies.forwarded.isEmpty(), "unexpected query");
                    System.out.println("SYNTHETIC_OK");
                }
            } finally {
                GatewayLab.gateway.disconnect();
            }
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
