import io.netty.buffer.ByteBuf;
import io.netty.channel.ChannelHandlerContext;
import io.netty.channel.ChannelOutboundHandlerAdapter;
import io.netty.channel.ChannelPromise;
import io.netty.util.ReferenceCountUtil;
import java.net.Socket;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.TimeUnit;

/** Replay only observed timing and sizes on synthetic routes. No remote uplink,
 *  no production frames. Tests TCP delivery, not the MasterOPC parser. */
public final class EveningReplay {
    // Inferred reply length, first byte (0 = no single), matching-size payload,
    // optional trailing byte, next request, delay to next 13-byte response.
    static final int[][] WINDOWS = {
        {25, 84, 351, 0,    10500, 348},
        {23,  0,7537, 0,    15270, 282},
        {45, 78, 360, 6158, 10377, 593},
        {57,109, 345, 1314, 10577, 312},
        {57, 78, 390, 9220, 10470, 344},
        {13, 62, 312, 0,    10407, 312},
        { 7,  0,6243, 0,    15354, 312}
    };
    static final byte[] SINGLE = {0};
    static final class Observer extends ChannelOutboundHandlerAdapter {
        volatile byte[] expected;
        public void write(ChannelHandlerContext ctx, Object message, ChannelPromise promise) {
            try {
                ByteBuf packet = (ByteBuf)message;
                byte[] data = new byte[8];
                if (packet.readableBytes() == 22) packet.getBytes(packet.readerIndex()+11, data);
                // Stock 2.9.1 adds one byte after the final EF of this exact
                // synthetic request. Do not accept arbitrary longer envelopes.
                if (packet.readableBytes() == 23 && io.netty.buffer.ByteBufUtil.hexDump(packet)
                        .equals("ab01000000000000000000010300840011c5ef1011f7cd"))
                    packet.getBytes(packet.readerIndex()+11, data);
                GatewayLab.tx.add(Arrays.equals(data,expected) ? System.nanoTime() : -1L);
                promise.setSuccess();
            } finally { ReferenceCountUtil.release(message); }
        }
        long request(Socket client, LateReplies.Block block) throws Exception {
            GatewayLab.require(GatewayLab.tx.isEmpty(), "unexpected forward");
            expected = block.query;
            LateReplies.send(client, block);
            long sent = GatewayLab.forwarded(1600);
            GatewayLab.require(sent > 0, "request missing");
            return sent;
        }
    }
    static double inject(long base, int offset, byte[] data, Socket reader) throws Exception {
        GatewayLab.waitUntil(base + offset * 1000000L);
        long t = System.nanoTime();
        GatewayLab.gateway.writeData(data);
        if (reader == null) return -1;
        GatewayLab.read(reader, data);
        double delay = (System.nanoTime() - base) / 1e6;
        System.out.printf(Locale.ROOT,"DELIVER bytes=%d scheduled=%d issued=%.3f received=%.3f%n",
                data.length, offset, (t-base)/1e6, delay);
        return delay;
    }
    static void trial(int mode, int sample, boolean keep) throws Exception {
        GatewayLab.stock();
        int[] row = WINDOWS[sample-1];
        LateReplies.Block initial = new LateReplies.Block(720, (row[0]-5)/2);
        Observer peer = new Observer();
        GatewayLab.init(mode, peer);
        try {
            double one = -1, body, trailing = -1;
            long at;
            try (Socket original = GatewayLab.client()) {
                inject(peer.request(original,initial), 150, initial.reply(3000),original);
                at = peer.request(original,initial);
                if (row[1]>0) one = inject(at,row[1],SINGLE,original);
                if (!keep) {
                    if (row[1]==0) GatewayLab.waitUntil(at+TimeUnit.SECONDS.toNanos(5));
                    original.close();
                }
                body = inject(at,row[2],initial.reply(3001),keep ? original : null);
                if (row[3]>0) trailing = inject(at,row[3],SINGLE,keep ? original : null);
                if (keep) GatewayLab.waitUntil(at+(row[4]-250)*1000000L);
            }
            GatewayLab.waitUntil(at+row[4]*1000000L);
            try (Socket next = GatewayLab.client()) {
                long retry = peer.request(next,LateReplies.FOUR);
                double fresh=inject(retry,row[5],LateReplies.FOUR.reply(3011),next);
                for (int value : new int[]{3021,3031})
                    inject(peer.request(next,LateReplies.FOUR),150,LateReplies.FOUR.reply(value),next);
                GatewayLab.require(GatewayLab.tx.isEmpty(), "extra forward");
                System.out.printf(Locale.ROOT, "REPLAY mode=%d sample=%d keep=%b single=%.3f body=%.3f trailing=%.3f retry=%.3f fresh=%.3f checks=2%n",
                        mode,sample,keep,one,body,trailing,(retry-at)/1e6,fresh);
            }
        } finally { GatewayLab.gateway.disconnect(); }
    }
    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length==3 && args[0].matches("[01]") && args[1].matches("[1-7]")
                    && args[2].matches("keep|close"),"mode 0|1, sample 1-7, keep|close");
            trial(Integer.parseInt(args[0]),Integer.parseInt(args[1]),args[2].equals("keep"));
            System.exit(0);
        } catch (Throwable error) {
            error.printStackTrace();
            System.exit(1);
        }
    }
}
