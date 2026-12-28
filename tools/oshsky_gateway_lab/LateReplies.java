import io.netty.buffer.ByteBuf;
import io.netty.channel.*;
import io.netty.util.ReferenceCountUtil;
import java.net.Socket;
import java.util.Arrays;
import java.util.Locale;
import java.util.concurrent.*;

/** FC03 late-frame fixture, one scenario per process, isolated networks only.
 *  The peer in rehearse mode checks the byte stream, never simulates tag quality.
 */
public final class LateReplies {
    static final int LAB_PORT = 46020;
    static final class Block {
        final int start, words;
        final byte[] query;
        Block(int start, int words) {
            this.start=start;
            this.words=words;
            query=GatewayLab.crc(new byte[]{1,3,(byte)(start>>>8),(byte)start,0,(byte)words});
        }
        byte[] reply(int value) {
            byte[] b=new byte[3+2*words];
            b[0]=1; b[1]=3; b[2]=(byte)(2*words);
            for(int i=0;i<words;i++) {
                b[3+2*i]=(byte)((value+i)>>>8);
                b[4+2*i]=(byte)(value+i);
            }
            return GatewayLab.crc(b);
        }
    }
    static final Block ONE=new Block(2840,1), FOUR=new Block(720,4),
            OTHER=new Block(2669,1), COUNTER=new Block(2840,17),
            LEFT=new Block(2329,1), RIGHT=new Block(2360,1);
    static final class Request {
        final Block block;
        final long at=System.nanoTime();
        Request(Block b) {block=b;}
    }
    static final BlockingQueue<Request> forwarded=new LinkedBlockingQueue<Request>();
    static final class Observe extends ChannelOutboundHandlerAdapter {
        public void write(ChannelHandlerContext ctx,Object msg,ChannelPromise p) {
            try {
                ByteBuf b=(ByteBuf)msg;
                Block seen=null;
                // Only accept a complete matching FC03 request inside the gateway envelope.
                if (b.readableBytes()==22) {
                    byte[] data=new byte[8];
                    b.getBytes(b.readerIndex()+11,data);
                    for(Block x:new Block[]{ONE,FOUR,OTHER,COUNTER,LEFT,RIGHT})
                        if(Arrays.equals(data,x.query)) seen=x;
                }
                forwarded.add(new Request(seen));
                p.setSuccess();
            } finally {ReferenceCountUtil.release(msg);}
        }
    }
    static Request request(int timeoutSeconds) throws Exception {
        Request r=forwarded.poll(timeoutSeconds,TimeUnit.SECONDS);
        GatewayLab.require(r!=null && r.block!=null,"missing or unexpected request");
        System.out.printf(Locale.ROOT,"RX %.3f R%d/%d%n",GatewayLab.ms(r.at),r.block.start,r.block.words);
        return r;
    }
    static void emit(Request r,int delay,byte[] frame,String kind)throws Exception {
        GatewayLab.waitUntil(r.at+delay*1000000L);
        long at=System.nanoTime();
        GatewayLab.gateway.writeData(frame);
        System.out.printf(Locale.ROOT,"TX %.3f delay=%.3f %s bytes=%d%n",
                GatewayLab.ms(at),(at-r.at)/1e6,kind,frame.length);
    }
    static void scenario(Block initial,Block retry,String kind)throws Exception {
        Request r=request(90);
        // Two polling cycles for the two-group profile. Fault the second read of R2669.
        for(int i=0;i<(initial==retry?2:4);i++) {
            if(i>0) r=request(25);
            Block expected=initial!=retry && i%2==0?retry:initial;
            GatewayLab.require(r.block==expected,"unexpected initial group order");
            if(i==(initial==retry?1:3)) break;
            emit(r,270,r.block.reply(3000),"baseline");
        }
        emit(r,270,new byte[]{0},"partial");
        Request next=request(35);
        GatewayLab.require(next.block==retry || next.block==initial,"unexpected retry");
        System.out.printf(Locale.ROOT,"RETRY after_request_ms=%.3f old_words=%d new_words=%d%n",
                (next.at-r.at)/1e6,initial.words,next.block.words);
        byte[] stale=initial.reply(3001);
        byte[] fresh=next.block.reply(3011);
        if(kind.equals("badcrc")) stale[stale.length-1]^=1;
        if(kind.equals("joined")) {
            byte[] both=Arrays.copyOf(stale,stale.length+fresh.length);
            System.arraycopy(fresh,0,both,stale.length,fresh.length);
            emit(next,270,both,"late+fresh");
        } else {
            int lag=kind.equals("near") || kind.equals("delayed") ? 230 : 150;
            if(!kind.equals("control")) emit(next,lag,stale,kind.equals("badcrc")?"badcrc":"late");
            if(!kind.equals("only")) emit(next,kind.equals("delayed")?410:270,fresh,"fresh");
        }
        for(int mark:new int[]{3021,3031}) {
            Request tail=request(35);
            GatewayLab.require(tail.block==initial || tail.block==retry,"unexpected control");
            emit(tail,270,tail.block.reply(mark),"check-"+mark);
        }
    }
    static void send(Socket s,Block b)throws Exception {
        s.getOutputStream().write(b.query);
    }
    static void rehearse(Block initial,Block retry,String kind)throws Exception {
        try(Socket old=GatewayLab.client()) {
            old.setSoTimeout(2000);
            if(initial!=retry) {
                send(old,retry);GatewayLab.read(old,retry.reply(3000));
            }
            send(old,initial);GatewayLab.read(old,initial.reply(3000));
            if(initial!=retry) {
                send(old,retry);GatewayLab.read(old,retry.reply(3000));
            }
            send(old,initial);GatewayLab.read(old,new byte[]{0});
            Thread.sleep(10000);
            try(Socket current=GatewayLab.client()) {
                current.setSoTimeout(2000);
                send(current,retry);
                long start=System.nanoTime();
                double late=-1, fresh=-1;
                if(!kind.equals("control")) {
                    byte[] before=initial.reply(3001);
                    if(kind.equals("badcrc")) before[before.length-1]^=1;
                    GatewayLab.read(current,before);
                    late=(System.nanoTime()-start)/1e6;
                }
                if(!kind.equals("only")) {
                    GatewayLab.read(current,retry.reply(3011));
                    fresh=(System.nanoTime()-start)/1e6;
                }
                GatewayLab.require(GatewayLab.closed(old),"old peer still open");
                for(int mark:new int[]{3021,3031}) {
                    send(current,retry);
                    GatewayLab.read(current,retry.reply(mark));
                }
                System.out.printf(Locale.ROOT,"STREAM case=%s words=%d/%d late_ms=%.3f fresh_ms=%.3f checks=2%n",
                        kind,initial.words,retry.words,late,fresh);
            }
        }
    }
    static void run(String[] args)throws Exception {
        GatewayLab.require((args.length==3 || (args.length==4 && args[0].equals("listen")
                && args[3].matches("[01]"))) && args[0].matches("listen|rehearse") &&
                args[1].matches("one|four|cross|counter|adjacent") &&
                args[2].matches("control|both|only|joined|badcrc|near|delayed"),
                "listen|rehearse one|four|cross|counter|adjacent control|both|only|joined|badcrc|near|delayed [listen mode 0|1]");
        boolean listen=args[0].equals("listen");
        int mode=args.length==4 ? Integer.parseInt(args[3]) : 1;
        Block first=args[1].equals("one")?ONE:args[1].equals("four")?FOUR:
                args[1].equals("counter")?COUNTER:args[1].equals("adjacent")?RIGHT:OTHER;
        Block second=first==OTHER?FOUR:first==RIGHT?LEFT:first;
        GatewayLab.stock();
        if(listen) GatewayLab.port=LAB_PORT;
        GatewayLab.init(mode,new Observe());
        try {
            GatewayLab.start=System.nanoTime();
            System.out.println("LAB serverListenType="+mode);
            System.out.println("READY "+args[0]+" "+args[1]+" "+args[2]);
            if(listen) {
                scenario(first,second,args[2]);
                Thread.sleep(1000);
                System.out.println("END transmission only; inspect the independent client trace");
            } else {
                FutureTask<Void> responder=new FutureTask<>(()->{scenario(first,second,args[2]);return null;});
                new Thread(responder).start();
                rehearse(first,second,args[2]);
                responder.get(2,TimeUnit.SECONDS);
                GatewayLab.require(forwarded.isEmpty(),"extra forward");
            }
        } finally {GatewayLab.gateway.disconnect();}
    }
    public static void main(String[] args) {
        try {run(args);System.exit(0);}
        catch(Throwable t) {t.printStackTrace();System.exit(1);}
    }
}
