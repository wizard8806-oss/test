import java.net.Socket;
import java.util.Locale;
import java.util.concurrent.FutureTask;

/** Replay measured byte counts and offsets. The payload and the held connection
 *  are synthetic. The old client leaves everything after the first byte unread. */
public final class FieldReplay {
    static final LateReplies.Block group=LateReplies.FOUR;
    final int[] offsets;
    final int repeat, fresh;
    FieldReplay(boolean first) {
        offsets=first?new int[]{155,454,7305,7523,7745}:new int[]{214,324};
        repeat=first?10407:10544;
        fresh=first?265:231;
    }
    static LateReplies.Request request(int timeout)throws Exception {
        LateReplies.Request r=LateReplies.request(timeout);
        GatewayLab.require(r.block==group,"only four words at R720");
        return r;
    }
    void replay()throws Exception {
        LateReplies.emit(request(90),270,group.reply(3000),"baseline");
        LateReplies.Request fault=request(25);
        for (int i=0;i<offsets.length;i++) {
            GatewayLab.waitUntil(fault.at+offsets[i]*1000000L);
            GatewayLab.require(LateReplies.forwarded.isEmpty(),"driver repeated during replay");
            LateReplies.emit(fault,offsets[i],i==1?group.reply(3001):new byte[]{0},i==1?"old":"single");
        }
        LateReplies.Request next=request(35);
        System.out.printf(Locale.ROOT,"RETRY after_request_ms=%.3f%n",(next.at-fault.at)/1e6);
        LateReplies.emit(next,fresh,group.reply(3011),"fresh");
        for(int mark:new int[]{3021,3031})
            LateReplies.emit(request(35),270,group.reply(mark),"check-"+mark);
    }
    void rehearse()throws Exception {
        try(Socket old=GatewayLab.client()) {
            LateReplies.send(old,group);
            GatewayLab.read(old,group.reply(3000));
            long t=System.nanoTime();
            LateReplies.send(old,group);
            GatewayLab.read(old,new byte[]{0});
            GatewayLab.waitUntil(t+repeat*1000000L);
            try(Socket next=GatewayLab.client()) {
                long sent=System.nanoTime();
                LateReplies.send(next,group);
                GatewayLab.read(next,group.reply(3011));
                double dt=(System.nanoTime()-sent)/1e6;
                GatewayLab.read(old,group.reply(3001));
                for(int i=2;i<offsets.length;i++) GatewayLab.read(old,new byte[]{0});
                GatewayLab.require(GatewayLab.closed(old),"old socket still open");
                for(int mark:new int[]{3021,3031}) {
                    LateReplies.send(next,group);
                    GatewayLab.read(next,group.reply(mark));
                }
                System.out.printf(Locale.ROOT,"FIELD old=3001 new=3011 fresh_ms=%.3f checks=2%n",dt);
            }
        }
    }
    static void run(String[] args)throws Exception {
        GatewayLab.require(args.length==2 && args[0].matches("listen|rehearse")
                && args[1].matches("0925|0949"),"listen|rehearse 0925|0949");
        FieldReplay test=new FieldReplay(args[1].equals("0925"));
        boolean listen=args[0].equals("listen");
        GatewayLab.stock();
        if(listen) GatewayLab.port=LateReplies.LAB_PORT;
        GatewayLab.init(1,new LateReplies.Observe());
        try {
            GatewayLab.start=System.nanoTime();
            System.out.println("READY "+args[0]+" "+args[1]);
            if(listen) {
                test.replay();
                Thread.sleep(1000);
                System.out.println("END transmission only; inspect the independent client trace");
            } else {
                FutureTask<Void> task=new FutureTask<>(()->{test.replay();return null;});
                new Thread(task).start();
                test.rehearse();
                task.get();
                GatewayLab.require(LateReplies.forwarded.isEmpty(),"unexpected query");
            }
        } finally {GatewayLab.gateway.disconnect();}
    }
    public static void main(String[] args) {
        try {run(args);System.exit(0);}
        catch(Throwable t){t.printStackTrace();System.exit(1);}
    }
}
