# PowerShell 7, disposable process. No live settings, credentials or remote endpoints.
# Candidate is the pinned offline output of prepare_oshsky_radio_detail.py.
param(
    [Parameter(Mandatory)][string]$Candidate,
    [Parameter(Mandatory)][ValidateSet(6000,10000,30000)][int]$WindowMs
)
$ErrorActionPreference='Stop'
$bytes=[IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Candidate).Path)
$digest=Get-FileHash -InputStream ([IO.MemoryStream]::new($bytes)) -Algorithm SHA256
if ($digest.Hash -ne '5e6b045cf5ff2e5deaa3863159e54369280cedce474f7760c354246d8730492e') {
    throw 'Unexpected Radio03 test input'
}
$source=[Text.Encoding]::ASCII.GetString($bytes)
$m=[regex]::Match($source,"(?s)Add-Type @svcTypeOptions -TypeDefinition @'\r?\n(.*?)\r?\n'@")
if (!$m.Success -or [regex]::Matches($m.Groups[1].Value,'Receive\(timer,6000\)').Count -ne 1) {
    throw 'Embedded class changed'
}
# No collector startup. Only change the wait in the in-memory comparison builds.
$code=$m.Groups[1].Value.Replace('Receive(timer,6000)',"Receive(timer,$WindowMs)")
$trial=@'
public static class ServiceWindow {
    const System.Reflection.BindingFlags PrivateField =
        System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance;

    static byte[] Reply(long target = 1, byte command = 78) {
        var payload = new List<byte>{1,5,command,0,0};
        int crc = TeleofisRadioService01.InnerCrc(payload.ToArray(), payload.Count);
        payload.Add((byte)crc);
        payload.Add((byte)(crc >> 8));
        var bytes = new List<byte>{192};
        foreach (byte b in payload) {
            if (b == 192 || b == 194 || b == 196) bytes.Add(196);
            bytes.Add((byte)(b == 192 || b == 194 ? b + 1 : b));
        }
        bytes.Add(194);
        return TeleofisRadioService01.CloudFrame(target, 0, bytes.ToArray());
    }

    static void ConsumeRequest(NetworkStream stream) {
        if (stream.ReadByte() != 171) throw new Exception("Missing local request");
        for (int i = 0; i < 1024; i++) {
            int value = stream.ReadByte();
            if (value == 205) return;
            if (value < 0) break;
        }
        throw new Exception("Incomplete local request");
    }

    static string Compare(int window, int delay, int prefix, string traffic = "quiet") {
        var loopback = System.Net.IPAddress.Loopback;
        var listener = new TcpListener(loopback, 0);
        listener.Start();
        try {
            using var app = new TeleofisRadioService01(new string('0',15));
            app.Connect(loopback.ToString(), ((System.Net.IPEndPoint)listener.LocalEndpoint).Port);
            using var peer = listener.AcceptTcpClient();
            var client = (TcpClient)app.GetType().GetField("client", PrivateField).GetValue(app);
            var local = (System.Net.IPEndPoint)client.Client.LocalEndPoint;
            var remote = (System.Net.IPEndPoint)peer.Client.RemoteEndPoint;
            if (local.Port != remote.Port || !local.Address.MapToIPv6().Equals(remote.Address.MapToIPv6()))
                throw new Exception("Unexpected local peer");
            var stream = peer.GetStream();
            stream.ReadTimeout = 4000;
            var list = TeleofisRadioService01.CloudFrame(0, 2, Encoding.UTF8.GetBytes(
                "<deviceList><devices><imei>"+app.TargetImei+"</imei><id>1</id></devices></deviceList>"));
            var reply = Reply();
            var sender = Task.Factory.StartNew(() => {
                ConsumeRequest(stream);
                stream.Write(list, 0, list.Length);
                ConsumeRequest(stream);
                if (traffic != "quiet") {
                    var extra = traffic == "list" ? list : traffic == "other" ? Reply(2) : Reply(1,123);
                    for (int i = 0; i < 8; i++) stream.Write(extra, 0, extra.Length);
                }
                if (prefix > 0) stream.Write(reply, 0, prefix);
                if (delay < 0) return; // Hold the connection open without completing the reply.
                Thread.Sleep(delay);
                stream.Write(reply, prefix, reply.Length - prefix);
            }, TaskCreationOptions.LongRunning);
            app.Login(1, String.Empty);
            var watch = Stopwatch.StartNew();
            string result = "OK";
            try { app.Authenticate(Array.Empty<byte>()); }
            catch (RadioServiceFailure01 e) {
                int frames = traffic == "quiet" ? 0 : 8;
                int targeted = traffic == "other_command" ? 8 : 0;
                if (e.Message != "MODEM_TIMEOUT_CMD78" || e.State != 2 || e.Fatal ||
                    !app.LastTransportDetail.Contains($" frames={frames} targetFrames={targeted} ")) throw;
                result = $"TIMEOUT_{frames}_{targeted}";
            }
            watch.Stop();
            sender.GetAwaiter().GetResult();
            // A complete list can remain buffered with inside=false. The next opening
            // delimiter clears that buffer. This seven-byte prefix has no escapes.
            var partial = (List<byte>)app.GetType().GetField("outer", PrivateField).GetValue(app);
            bool inside = (bool)app.GetType().GetField("inside", PrivateField).GetValue(app);
            bool prefixMatches = prefix == 0 ? !inside : inside && partial.Count == prefix - 1;
            bool expectReply = delay >= 0 && delay < window;
            if ((result == "OK") != expectReply ||
                (!expectReply && watch.ElapsedMilliseconds < window) ||
                (!expectReply && traffic == "quiet" && !prefixMatches))
                throw new Exception($"Unexpected result for {window}/{delay}/{prefix}/{traffic}");
            return $"{window},{delay},{prefix},{traffic},{result},{watch.ElapsedMilliseconds}";
        } finally { listener.Stop(); }
    }

    public static string[] Run(int window) {
        var cases = new List<Task<string>>();
        foreach (int delay in new[]{500, 8000, 13000, -1})
            foreach (int prefix in new[]{0, 7})
                cases.Add(Task.Factory.StartNew(() => Compare(window, delay, prefix), TaskCreationOptions.LongRunning));
        if (window == 6000) {
            foreach (string traffic in new[]{"list", "other", "other_command"})
                foreach (int delay in new[]{-1, 500})
                    cases.Add(Task.Factory.StartNew(() => Compare(window, delay, 0, traffic), TaskCreationOptions.LongRunning));
        }
        return cases.ConvertAll(job => job.GetAwaiter().GetResult()).ToArray();
    }
}
'@
Add-Type -TypeDefinition ("using System.Threading; using System.Threading.Tasks;`n"+$code+"`n"+$trial)
'wait_ms,reply_delay_ms,prefix_bytes,traffic,result,elapsed_ms'
[ServiceWindow]::Run($WindowMs)
