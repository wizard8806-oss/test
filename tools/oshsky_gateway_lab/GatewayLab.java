import com.teleofis.tcpclient.Dispatcher;
import com.teleofis.tcpclient.bridge.Server;
import com.teleofis.tcpclient.configuration.ConfigurationManager;
import com.teleofis.tcpclient.model.Device;
import com.teleofis.tcpclient.model.DeviceList;
import com.teleofis.tcpclient.model.Model;
import com.teleofis.tcpclient.model.ModelManager;
import io.netty.buffer.ByteBuf;
import io.netty.channel.*;
import io.netty.channel.embedded.EmbeddedChannel;
import io.netty.util.ReferenceCountUtil;
import java.io.*;
import java.net.*;
import java.util.*;
import java.util.concurrent.*;

/** Offline Gateway 2.9.1 component experiment. Never starts the M2M24 client.
 *  Stock transport is only for a fresh, loopback-only network namespace.
 *  The outgoing peer is an EmbeddedChannel, all FC03 data are synthetic.
 */
public final class GatewayLab {
    static final int PERIOD = 10000, RTT = 270, RELEASE = 115000;
    static final InetAddress LOOP = InetAddress.getLoopbackAddress();
    static final BlockingQueue<Long> tx = new LinkedBlockingQueue<Long>();
    static final byte[] query = crc(new byte[]{1,3,11,24,0,1}); // R2840
    static final byte[] early = answer(3000), late = answer(3001);
    static long start;
    static Server gateway;
    static int port;

    static void require(boolean ok, String why) {
        if (!ok) throw new IllegalStateException(why);
    }
    static byte[] crc(byte[] data) {
        int c = 65535;
        for (byte b:data) {
            c ^= b & 255;
            for (int i=0; i<8; i++) c = (c >>> 1) ^ ((c & 1) != 0 ? 40961 : 0);
        }
        byte[] frame = Arrays.copyOf(data,data.length+2);
        frame[data.length]=(byte)c;
        frame[data.length+1]=(byte)(c>>>8);
        return frame;
    }
    static byte[] answer(int v) {
        return crc(new byte[]{1,3,2,(byte)(v>>>8),(byte)v});
    }
    // Observe forwarding at the input to the in-memory uplink.
    static final class Sink extends ChannelOutboundHandlerAdapter {
        public void write(ChannelHandlerContext ctx, Object msg, ChannelPromise p) {
            try {
                ByteBuf b = (ByteBuf)msg;
                boolean found = false;
                for(int i=b.readerIndex();i<=b.writerIndex()-query.length;i++) {
                    boolean match = true;
                    for(int j=0;j<query.length;j++) if(b.getByte(i+j)!=query[j]) match=false;
                    if(match) found=true;
                }
                tx.add(found ? System.nanoTime() : -1L);
                p.setSuccess();
            } finally { ReferenceCountUtil.release(msg); }
        }
    }
    static void init(int mode) throws Exception {
        init(mode, new Sink());
    }
    static void init(int mode, ChannelOutboundHandlerAdapter observer) throws Exception {
        ConfigurationManager.INSTANCE.get().serverListenType=mode;
        EmbeddedChannel uplink=new EmbeddedChannel(observer,new ChannelInboundHandlerAdapter());
        Dispatcher.INSTANCE.registerClientContext(uplink.pipeline().lastContext());
        Device d=new Device();
        d.setId(1); d.setName("lab"); d.setEnabled(true); d.setExternalPort(port); d.setChannel(uplink);
        Model model=new Model();
        model.setDeviceList(new DeviceList(Collections.singletonList(d)));
        model.setStarted(true);
        ModelManager.INSTANCE.setModel(model);
        gateway=new Server(d);
        require(gateway.connect(),"bind failed");
        Thread.sleep(200);
    }
    static void waitUntil(long deadline) throws Exception {
        long delay;
        while((delay=deadline-System.nanoTime())>0) TimeUnit.NANOSECONDS.sleep(delay);
    }
    static double ms(long absolute) {return (absolute-start)/1e6;}
    static void mark(String name) {System.out.printf(Locale.ROOT,"LAB %s %.3f%n",name,ms(System.nanoTime()));}
    static Socket client() throws Exception {
        Socket s=new Socket(LOOP,port);
        s.setSoTimeout(1200);
        s.setTcpNoDelay(true);
        return s;
    }
    static void send(Socket s) throws Exception {
        require(tx.isEmpty(),"unexpected uplink before request");
        s.getOutputStream().write(query);
    }
    static long forwarded(int limitMs) throws Exception {
        Long t=tx.poll(limitMs,TimeUnit.MILLISECONDS);
        require(t==null || t!=-1L,"query mismatch");
        return t==null ? 0 : t;
    }
    static void read(Socket s, byte[] expected) throws Exception {
        byte[] buf=new byte[expected.length];
        new DataInputStream(s.getInputStream()).readFully(buf);
        require(Arrays.equals(buf,expected),"unexpected reply");
    }
    static boolean closed(Socket s) throws Exception {
        s.setSoTimeout(160);
        try {int b=s.getInputStream().read();require(b==-1,"unexpected byte");return true;}
        catch(SocketTimeoutException e){return false;}
        catch(SocketException e){return true;}
        finally {if(!s.isClosed()) s.setSoTimeout(1200);}
    }
    static void run(int mode,String kind,String speed) throws Exception {
        boolean quick=speed.equals("quick");
        int tick=quick ? 400 : speed.equals("3s") ? 3000 : speed.equals("1s") ? 1000 : PERIOD;
        int release=quick ? 4600 : RELEASE;
        int delay=quick ? 60 : RTT;
        boolean held=kind.equals("held");
        boolean waiting=kind.equals("late") || kind.equals("latefree");
        init(mode);
        try(Socket old=client()){
            send(old);require(forwarded(1000)>0,"initial forward");
            gateway.writeData(early);read(old,early);
            send(old);require(forwarded(1000)>0,"fault forward");
            gateway.writeData(new byte[]{0});read(old,new byte[]{0});
            start=System.nanoTime();
            mark("partial");
            if(kind.equals("free") || kind.equals("latefree")) old.close();
            if(kind.equals("fin")) old.shutdownOutput();
            int refused=0;
            long firstTx=0;
            boolean down=kind.equals("down");
            // Keep the hold duration fixed across retry schedules. At 1 s a
            // retry coincides with release, so request the close first.
            for(int i=1;i<=release/tick+2;i++) {
                if((held||down) && !old.isClosed() && i*tick>=release) {
                    waitUntil(start+release*1000000L);
                    old.close();mark("release");
                }
                waitUntil(start+i*tick*1000000L);
                try(Socket retry=client()){
                    mark("attempt");
                    try{send(retry);}catch(SocketException e){mark("peer-close-on-write");}
                    if(waiting && i==1) {
                        // The same valid seven-byte, same-address FC03 reply in both modes.
                        // Arrives after a later query, but before any fresh response.
                        waitUntil(start+(tick+(quick ? 30 : 150))*1000000L);
                        mark("inject-late");
                        gateway.writeData(late);
                    }
                    long t=forwarded(quick ? 150 : 650);
                    if(t==0){
                        require(closed(retry),"unconfirmed rejection");
                        refused++;
                        mark("rejected");
                        if(waiting && i==1) {
                            read(old,late);mark("late-on-old");
                            old.close();
                        }
                        continue;
                    }
                    if(firstTx==0) firstTx=t;
                    if(waiting && i==1) {
                        read(retry,late);
                        mark("late-on-new");
                    }
                    if(down && i*tick<release) {
                        mark("forward-no-reply");
                        waitUntil(start+((i+1)*tick-50)*1000000L);
                        continue;
                    }
                    waitUntil(t+delay*1000000L);
                    byte[] fresh=answer(3001+10*i);
                    gateway.writeData(fresh);read(retry,fresh);
                    long now=System.nanoTime();
                    boolean previousClosed=old.isClosed()||closed(old);
                    require(tx.isEmpty(),"extra forward");
                    require(previousClosed,"old socket still receiving");
                    System.out.printf(Locale.ROOT,
                         "RESULT mode=%d case=%s tick=%d refused=%d first_tx_ms=%.3f forward_ms=%.3f fresh_ms=%.3f previousClosed=%s%n",
                         mode,kind,tick,refused,ms(firstTx),ms(t),ms(now),previousClosed);
                    return;
                }
            }
            throw new IOException("no recovery within test window");
        } finally {gateway.disconnect();}
    }
    /** Public Java 8 socket test interface, confined to this test JVM. The
     *  in-memory option does not open a TCP listener, resolve hosts, create
     *  OS sockets or require changing any system configuration. */
    @SuppressWarnings("deprecation")
    static final class MemoryPort extends SocketImpl {
        static final int TEST_PORT = 46020; // an internal label only
        static final BlockingQueue<MemoryPort> pending = new LinkedBlockingQueue<MemoryPort>();
        static void install() throws IOException {
            SocketImplFactory factory = MemoryPort::new;
            ServerSocket.setSocketFactory(factory);
            Socket.setSocketImplFactory(factory);
            GatewayLab.port=TEST_PORT;
        }
        static final class Pipe extends InputStream {
            final BlockingQueue<Integer> bytes = new LinkedBlockingQueue<Integer>();
            int timeout;
            volatile boolean closed;
            public int read() throws IOException {
                try {
                    if(closed && bytes.isEmpty()) return -1;
                    Integer n = timeout==0 ? bytes.take() : bytes.poll(timeout, TimeUnit.MILLISECONDS);
                    if(n==null) throw new SocketTimeoutException();
                    return n;
                } catch(InterruptedException e){ Thread.currentThread().interrupt(); throw new InterruptedIOException(); }
            }
            // After a blocking read, wait for the writer to finish enqueueing
            // this buffer before deciding how many more bytes can be drained.
            public synchronized int available(){return bytes.size();}
            public int read(byte[] b,int off,int n) throws IOException {
                if(n==0) return 0;
                int v=read();
                if(v<0) return -1;
                int k=1;
                b[off]=(byte)v;
                while(k<n && available()>0) {
                    int x=read();
                    if(x<0) break;
                    b[off+k++]=(byte)x;
                }
                return k;
            }
            public synchronized void close(){if(!closed){closed=true;bytes.add(-1);}}
        }
        static final class Out extends OutputStream {
            final Pipe peer;
            Out(Pipe p){peer=p;}
            public void write(int b)throws IOException {
                if(peer.closed) throw new SocketException("end of test pipe");
                peer.bytes.add(b&255);
            }
            public void write(byte[] b,int off,int n)throws IOException{
                synchronized(peer) {
                    for(int i=0;i<n;i++)write(b[off+i]);
                }
            }
            public void close(){peer.close();}
        }
        Pipe in=new Pipe();
        Out out;
        boolean listener;
        protected void create(boolean stream)throws IOException {
            if(!stream)throw new SocketException("stream only");
            fd=new FileDescriptor();
        }
        protected void bind(InetAddress ip,int n)throws IOException {
            if(n!=TEST_PORT)throw new SocketException("test port only");
            localport=n; address=LOOP;
        }
        protected void listen(int n){listener=true;}
        protected void connect(String ip,int n)throws IOException {throw new SocketException("no hostnames");}
        protected void connect(SocketAddress a,int t)throws IOException {
            InetSocketAddress inet=(InetSocketAddress)a;
            connect(inet.getAddress(),inet.getPort());
        }
        protected void connect(InetAddress ip,int n)throws IOException {
            if(!LOOP.equals(ip)||n!=TEST_PORT)throw new SocketException("test peer only");
            address=LOOP; port=n;
            out=new Out(new Pipe());
            pending.add(this);
        }
        protected void accept(SocketImpl impl)throws IOException {
            try {
                MemoryPort a=(MemoryPort)impl;
                MemoryPort sender=pending.poll(150,TimeUnit.SECONDS);
                if(sender==null) throw new SocketTimeoutException();
                if(sender==this) throw new SocketException("done");
                a.address=LOOP; a.localport=TEST_PORT; a.port=1;
                a.in=sender.out.peer; a.out=new Out(sender.in);
            } catch(InterruptedException e){Thread.currentThread().interrupt();throw new InterruptedIOException();}
        }
        public void setOption(int key,Object val){if(key==SO_TIMEOUT)in.timeout=(Integer)val;}
        public Object getOption(int key){if(key==SO_BINDADDR) return LOOP;if(key==SO_TIMEOUT)return in.timeout;return false;}
        protected InputStream getInputStream(){return in;}
        protected OutputStream getOutputStream(){return out;}
        protected int available(){return in.available();}
        protected void shutdownInput(){in.close();}
        protected void shutdownOutput(){if(out!=null)out.close();}
        protected void close(){
            if(listener)pending.add(this);
            shutdownInput();shutdownOutput();
        }
        protected void sendUrgentData(int v)throws IOException{throw new IOException("unsupported");}
    }
    static void stock() throws Exception {
        Enumeration<NetworkInterface> it=NetworkInterface.getNetworkInterfaces();
        while(it.hasMoreElements()) {
            NetworkInterface nic=it.nextElement();
            require(nic.isLoopback(),"isolated network namespace required");
        }
        try(ServerSocket reserve=new ServerSocket(0,1,LOOP)){port=reserve.getLocalPort();}
    }
    public static void main(String[] a) {
        try {
            require(a.length==4 && a[3].matches("memory|isolated") && a[0].matches("[01]") && a[1].matches("held|free|late|down|latefree|fin")
                    && a[2].matches("quick|timed|3s|1s"),"mode scenario speed transport");
            if (a[3].equals("memory")) MemoryPort.install(); else stock();
            run(Integer.parseInt(a[0]),a[1],a[2]);
            System.exit(0);
        }catch(Throwable t){t.printStackTrace();System.exit(1);}
    }
}
