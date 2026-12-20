program QueueFixture;
uses SysUtils;
const fomRewrite=1; fcpUTF8=2;
var Stream: Text;
function FileExists(Name, Path: string): Boolean;
begin Result:=SysUtils.FileExists(Path+Name); end;
function TextFileOpen(Name,Path:string;Mode,Encoding:Integer):Boolean;
begin
  Assign(Stream,Path+Name);
  Rewrite(Stream);
  Result:=True;
end;
procedure TextFileWriteLn(Line:string);
begin WriteLn(Stream, Line); end;
procedure TextFileClose;
begin Close(Stream); end;

@@QUEUE@@

var i: Integer; Ok: Boolean;
begin
  for i:=1 to 1874 do begin
    Ok:=LabEnqueue(17,i,1700000000000+i*1000,
        LabValue(i<>91,3800),'4300','48000','18000','42000','16000','0','0',
        LabValue((i<901) or (i>=916),35000*Ord(i<901)),
        LabValue((i<901) or (i>=916),11000*Ord(i<901)));
    if not Ok then Halt(1);
  end;
  if LabEnqueue(17,1,1700000001000,'0','0','0','0','0','0','0','0','0','0') then Halt(2);
end.
