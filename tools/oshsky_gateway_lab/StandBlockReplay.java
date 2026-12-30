import java.io.DataInputStream;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.net.Socket;
import java.util.Arrays;

/** File fixtures only. The isolated 2.9.1 TCP server uses an in-memory uplink.
 * The artificial query address is unrelated to the private PDW or any device.
 */
public final class StandBlockReplay {
    static void run() throws Exception {
        GatewayLab.stock();  // loopback-only namespace, ephemeral listener
        EveningReplay.Observer peer = new EveningReplay.Observer();
        peer.expected = new LateReplies.Block(132, 80).query;
        GatewayLab.init(0, peer);
        try (Socket client = GatewayLab.client();
             DataInputStream source = new DataInputStream(new FileInputStream("images.bin"));
             FileOutputStream output = new FileOutputStream("observed.bin")) {
            DataInputStream downstream = new DataInputStream(client.getInputStream());
            for (int i = 0; i < 67; ++i) {
                byte[] packet = new byte[165];
                source.readFully(packet);
                GatewayLab.require(packet[0] == 1 && packet[1] == 3 && (packet[2]&255) == 160
                        && Arrays.equals(GatewayLab.crc(Arrays.copyOf(packet, 163)), packet), "fixture");
                client.getOutputStream().write(peer.expected);
                GatewayLab.require(GatewayLab.forwarded(2000) > 0, "missing query");
                if (i % 2 == 0) {
                    GatewayLab.gateway.writeData(packet);
                } else {
                    int cut = i * 2;
                    GatewayLab.gateway.writeData(Arrays.copyOf(packet, cut));
                    GatewayLab.gateway.writeData(Arrays.copyOfRange(packet, cut, packet.length));
                }
                byte[] result = new byte[165];
                downstream.readFully(result);
                GatewayLab.require(Arrays.equals(packet, result), "changed reply");
                output.write(result);
            }
            GatewayLab.require(source.read() == -1 && GatewayLab.tx.isEmpty(), "extra input");
            System.out.println("STAND 67 OK");
        } finally {
            GatewayLab.gateway.disconnect();
        }
    }

    public static void main(String[] args) {
        try {
            GatewayLab.require(args.length == 0, "no arguments");
            run();
            System.exit(0);
        } catch (Throwable t) {
            t.printStackTrace();
            System.exit(1);
        }
    }
}
