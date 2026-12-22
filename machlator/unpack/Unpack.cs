// Games added on the device: the player's own packages (NSP, NSZ, XCI, XCZ: the base game, its update and DLC) and their own prod.keys become the build folder that
// scripts/build_ipa_from_nsp.py makes (<title ID>_build/extract/v<version>/ExeFS, RomFS.img, control.nacp, icon.jpg; aoc/<index>.img), in one process and with no other program.
// The files are written by dm/tools/nx_extract/Program.cs, compiled in unchanged; what it lacks is here: NSZ / XCZ read in place, packages told apart by their content metas,
// progress, a stop, and errors the window can show. The NCZ reader and the package tables come from the owner's own on-device installer.
//   nxu_scan(args, out, size, progress)      args, one per line: log, prod.keys, title.keys or "-", then the packages
//       out: "game\t<title ID>\t<name>\t<display version>\t<version>\t<DLC>\t<bytes needed>\t<what is missing or empty>" and "bad\t<file>\t<why>" lines
//   nxu_unpack(args, out, size, progress)    args: log, prod.keys, title.keys or "-", title ID, the folder for games, free bytes there, then the packages; out: the folder made
//   Both return 0, or: 2 nothing to read, 3 damaged, 4 a key is missing, 5 the base game is missing, 6 no space (out: the bytes missing), 7 stopped,
//   8 the folder is there and was not made here, -1 anything else; out then holds the reason.
// Key values are never written anywhere.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using LibHac;
using LibHac.Common;
using LibHac.Common.Keys;
using LibHac.Fs;
using LibHac.Fs.Fsa;
using LibHac.FsSystem;
using LibHac.Spl;
using LibHac.Tools.Fs;
using LibHac.Tools.FsSystem;
using LibHac.Tools.FsSystem.NcaUtils;
using LibHac.Tools.FsSystem.RomFs;
using Microsoft.Win32.SafeHandles;
using Path = System.IO.Path;

static class Unpack
{
    // ---- what the window calls ----
    [UnmanagedCallersOnly(EntryPoint = "nxu_scan")]
    public static int ScanEntry(IntPtr args, IntPtr output, int size, IntPtr progress) => With(args, output, size, progress, 3, Scan);
    [UnmanagedCallersOnly(EntryPoint = "nxu_unpack")]
    public static int UnpackEntry(IntPtr args, IntPtr output, int size, IntPtr progress) => With(args, output, size, progress, 6, Run);

    // The progress block (machlator/app/main.m, struct nxu_progress): the same layout
    const int P_STAGE = 0, P_CANCEL = 4, P_DONE = 8, P_TOTAL = 16, P_DETAIL = 24, P_DETAIL_LEN = 256;
    const int S_READ = 1, S_DECOMPRESS = 2, S_CODE = 3, S_FILES = 4, S_DLC = 5;
    static IntPtr g_p;
    static long g_done, g_total;

    class Fail : Exception { public readonly int Code; public Fail(int c, string m) : base(m) { Code = c; } }

    static int With(IntPtr args, IntPtr output, int size, IntPtr progress, int least, Func<string[], string> work)
    {
        g_p = progress;
        TextWriter o = Console.Out, e = Console.Error; StreamWriter log = null;
        int rc = -1; string text;
        try
        {
            string[] a = (Marshal.PtrToStringUTF8(args) ?? "").Split('\n', StringSplitOptions.RemoveEmptyEntries);
            log = new StreamWriter(a[0], true) { AutoFlush = true }; Console.SetOut(log); Console.SetError(log);
            if (a.Length <= least) throw new Fail(2, "no packages");
            text = work(a); rc = 0;
        }
        catch (OperationCanceledException) { rc = 7; text = "stopped"; }
        catch (Fail f) { rc = f.Code; text = f.Message; }
        catch (Exception x) when (x.GetType().Name == "MissingKeyException") { rc = 4; text = x.Message; }
        catch (HorizonResultException x) when (HashError(x)) { rc = 3; text = "a hash check failed"; Log(x.ToString()); }
        catch (Exception x) when (x is IOException && ((x.HResult & 0xFFFF) == 28 || x.Message.Contains("No space"))) { rc = 6; text = "the storage is full"; }
        catch (Exception x) { text = $"{x.GetType().Name}: {x.Message}"; Log(x.ToString()); }
        finally { foreach (IDisposable d in g_open) d.Dispose(); g_open.Clear(); }
        if (log != null) { Log(rc == 0 ? "done" : $"[RED] {rc}: {text}"); Console.SetOut(o); Console.SetError(e); log.Dispose(); }
        Put(output, size, text);
        return rc;
    }
    static void Log(string s) => Console.WriteLine($"[unpack] {s}");
    static bool HashError(HorizonResultException e) => e.ResultValue.Module == 2 && e.ResultValue.Description >= 4600 && e.ResultValue.Description < 4700;

    static void Put(IntPtr at, int size, string s)   // UTF-8, cut at a whole character
    {
        if (at == IntPtr.Zero || size <= 0) return;
        byte[] b = Encoding.UTF8.GetBytes(s ?? ""); int n = Math.Min(b.Length, size - 1);
        while (n > 0 && n < b.Length && (b[n] & 0xC0) == 0x80) n--;
        Marshal.Copy(b, 0, at, n); Marshal.WriteByte(at, n, 0);
    }
    static void Stage(int s, string detail, long total)
    {
        g_done = 0; g_total = total; Log($"stage {s}: {detail}, {total} bytes");
        if (g_p == IntPtr.Zero) return;
        Marshal.WriteInt64(g_p, P_DONE, 0); Marshal.WriteInt64(g_p, P_TOTAL, total); Put(g_p + P_DETAIL, P_DETAIL_LEN, detail); Marshal.WriteInt32(g_p, P_STAGE, s);
    }
    static void Moved(long n) { g_done += n; if (g_p != IntPtr.Zero) Marshal.WriteInt64(g_p, P_DONE, Math.Min(g_done, g_total)); }
    static void Check() { if (g_p != IntPtr.Zero && Marshal.ReadInt32(g_p, P_CANCEL) != 0) throw new OperationCanceledException(); }

    // ---- the packages' games ----
    class Game
    {
        public ulong App; public Pkg Base, Update; public SortedDictionary<ulong, Pkg> Dlc = new SortedDictionary<ulong, Pkg>();
        public Pkg Newest => Update ?? Base;
        public long Need   // an upper estimate from the packages: the RomFS is not larger than the program NCAs it comes from; a solid NCZ is decompressed to a file first
        {
            get
            {
                long n = 64 << 20;
                foreach (Pkg p in new[] { Base, Update }) if (p != null) n += p.Program.NcaSize + p.Program.TempNeed;
                foreach (Pkg p in Dlc.Values) n += p.Data.NcaSize + p.Data.TempNeed;
                return n;
            }
        }
    }

    static KeySet Keys(string prod, string title)
    {
        KeySet ks = ExternalKeyReader.ReadKeyFile(prod, title == "-" ? null : title);
        if (ks.HeaderKey.IsZeros()) throw new Fail(4, "prod.keys has no header_key");
        return ks;
    }

    static SortedDictionary<ulong, Game> Read(KeySet ks, ArraySegment<string> files, List<(string, string)> bad)
    {
        var games = new SortedDictionary<ulong, Game>(); int k = 0;
        foreach (string f in files)
        {
            Check(); Stage(S_READ, Path.GetFileName(f), 0);
            try
            {
                foreach (Pkg p in Dump.Open(f, ks).Packages(ks))
                {
                    Log($"{Path.GetFileName(f)}: {p.Type:x2} {p.Tid:x16} v{p.Version}, application {p.App:x16}");
                    if (!games.TryGetValue(p.App, out Game g)) games[p.App] = g = new Game { App = p.App };
                    if (p.Type == 0x80 && p.Program != null && (g.Base == null || p.Version > g.Base.Version)) g.Base = p;
                    else if (p.Type == 0x81 && p.Program != null && (g.Update == null || p.Version > g.Update.Version)) g.Update = p;
                    else if (p.Type == 0x82 && p.Data != null && (!g.Dlc.TryGetValue(p.Tid, out Pkg d) || p.Version > d.Version)) g.Dlc[p.Tid] = p;
                    k++;
                }
            }
            catch (Exception x) when (x is not OperationCanceledException)
            {
                Log($"{Path.GetFileName(f)}: {x}");
                bad.Add((Path.GetFileName(f), x is HorizonResultException h && HashError(h) ? "damaged, or the keys do not fit it" : x.Message.Split('\n')[0]));
            }
        }
        Log($"{k} packages of {games.Count} games in {files.Count} files, {bad.Count} not read");
        return games;
    }

    static string Clean(string s) => (s ?? "").Replace('\t', ' ').Replace('\n', ' ').Trim();

    static string Scan(string[] a)
    {
        KeySet ks = Keys(a[1], a[2]); var bad = new List<(string, string)>(); var text = new StringBuilder();
        foreach (Game g in Read(ks, new ArraySegment<string>(a, 3, a.Length - 3), bad).Values)
        {
            string name = "", display = "", why = "";
            Pkg p = g.Newest;
            if (g.Base == null) why = "base";
            if (p != null)
                try { (name, display, _) = About(g, ks, null); }
                catch (Exception x) when (x is not OperationCanceledException) { Log($"{g.App:x16}: no name: {x.Message}"); }
            if (p != null && why == "") try { Openable(ks, g.Base.Program.Open(ks, null, true), g.Base); if (g.Update != null) Openable(ks, g.Update.Program.Open(ks, null, true), g.Update); } catch (Fail f) { why = f.Message; }
            text.Append($"game\t{g.App:X16}\t{Clean(name)}\t{Clean(display)}\t{p?.Version ?? 0}\t{g.Dlc.Count}\t{(g.Base == null ? 0 : g.Need)}\t{Clean(why)}\n");
        }
        foreach (var (f, why) in bad) text.Append($"bad\t{Clean(f)}\t{Clean(why)}\n");
        return text.ToString();
    }

    // Stops when the keys cannot open an NCA: the name of the key it lacks (as nx_extract's MissingKey names it), never a value
    static void Openable(KeySet ks, Nca n, Pkg p)
    {
        bool opens = true;
        for (int i = 0; i < 4; i++) if (n.SectionExists(i) && !n.CanOpenSection(i)) opens = false;
        if (opens) return;
        int rev = Math.Max(n.Header.KeyGeneration - 1, 0); string file = Path.GetFileName(p.Dump.PathName);
        if (n.Header.HasRightsId && !ks.ExternalKeySet.Contains(new RightsId(n.Header.RightsId))) throw new Fail(4, $"{file}: no ticket and no title key for {Convert.ToHexString(n.Header.RightsId).ToLowerInvariant()}");
        throw new Fail(4, $"{file}: prod.keys has no {(n.Header.HasRightsId ? "titlekek" : "key_area_key_application")}_{rev:x2}");
    }

    // ---- control data: the name, the display version, the icon ----
    static (string Name, string Display, byte[] Nacp) About(Game g, KeySet ks, string dir)
    {
        Content c = g.Update?.Control ?? g.Base?.Control;
        if (c == null) return ("", "", null);
        IFileSystem fs = c.Open(ks, null).OpenFileSystem(NcaSectionType.Data, IntegrityCheckLevel.ErrorOnInvalid);
        byte[] nacp = ReadAll(fs, "/control.nacp");
        if (dir != null)
        {
            File.WriteAllBytes(Path.Combine(dir, "control.nacp"), nacp);
            string icon = null;
            foreach (DirectoryEntryEx e in fs.EnumerateEntries("icon_*.dat", SearchOptions.Default))
                if (icon == null || e.Name == "icon_AmericanEnglish.dat" || e.Name == "icon_BritishEnglish.dat" && icon != "/icon_AmericanEnglish.dat") icon = "/" + e.Name;
            if (icon != null) File.WriteAllBytes(Path.Combine(dir, "icon.jpg"), ReadAll(fs, icon));
        }
        return (TitleName(nacp), Encoding.ASCII.GetString(nacp, 0x3060, 0x10).Split('\0')[0], nacp);
    }
    // As nx_extract's TitleName: 16 languages of 0x300 bytes, or, from newer SDKs, a u16 size and raw deflate of 32 of them; the first name there is
    static string TitleName(byte[] nacp)
    {
        byte[] t = nacp; int n = nacp[0] | nacp[1] << 8;
        if (n > 0 && n <= 0x2ffe)
            try
            {
                using var z = new System.IO.Compression.DeflateStream(new MemoryStream(nacp, 2, n), System.IO.Compression.CompressionMode.Decompress);
                var m = new MemoryStream(); z.CopyTo(m);
                if (m.Length == 0x6000) t = m.ToArray();
            }
            catch (InvalidDataException) { }
        for (int i = 0; i < (t == nacp ? 16 : 32); i++)
        {
            int z = Array.IndexOf(t, (byte)0, i * 0x300, 0x200), len = (z < 0 ? 0x200 : z - i * 0x300);
            if (len > 0) return Encoding.UTF8.GetString(t, i * 0x300, len);
        }
        return "";
    }
    static byte[] ReadAll(IFileSystem fs, string path)
    {
        using var f = new UniqueRef<IFile>();
        fs.OpenFile(ref f.Ref, path.ToU8Span(), OpenMode.Read).ThrowIfFailure();
        f.Get.GetSize(out long n).ThrowIfFailure();
        byte[] v = new byte[n]; f.Get.Read(out long got, 0, v, ReadOption.None).ThrowIfFailure();
        if (got != n) throw new IOException($"{path}: read {got} of {n} bytes");
        return v;
    }

    // ---- one game into its build folder ----
    public const string Marker = "nxnative-game.txt";   // in every folder made here; state=unpacked is written last, so any other state is not a finished game
    static string Run(string[] a)
    {
        KeySet ks = Keys(a[1], a[2]); ulong app = Convert.ToUInt64(a[3], 16); string games = a[4]; long free = long.Parse(a[5]);
        var bad = new List<(string, string)>();
        if (!Read(ks, new ArraySegment<string>(a, 6, a.Length - 6), bad).TryGetValue(app, out Game g)) throw new Fail(2, $"{app:x16} is not among the packages");
        if (g.Base == null) throw new Fail(5, "the base game is not among the packages");
        string dst = Path.Combine(games, $"{app:X16}_build"), ex = Path.Combine(dst, "extract", $"v{g.Newest.Version}"), tmp = Path.Combine(dst, "unpack_tmp"), marker = Path.Combine(dst, Marker);
        bool made = File.Exists(marker), began = !made, ok = false;   // began: what the folder holds is this run's
        if (!made && Directory.Exists(dst)) throw new Fail(8, dst);   // someone else's folder is left alone
        try
        {
            if (!made) { Directory.CreateDirectory(dst); File.WriteAllText(marker, "state=unpacking\n"); }
            Remove(tmp);
            long temp = g.Base.Program.TempNeed + (g.Update?.Program.TempNeed ?? 0);   // a large solid NCZ is decompressed to a file beside the result first
            if (temp > free) throw new Fail(6, $"{temp + g.Need - free}");
            Nca bas = g.Base.Program.Open(ks, tmp), upd = g.Update?.Program.Open(ks, tmp);
            Openable(ks, bas, g.Base); if (upd != null) Openable(ks, upd, g.Update);
            if (upd == null && Sparse(bas)) throw new Fail(5, "the base game's program leaves out data that its update holds: add the update too");
            Func<IFileSystem> code = () => upd != null ? bas.OpenFileSystemWithPatch(upd, NcaSectionType.Code, IntegrityCheckLevel.ErrorOnInvalid) : bas.OpenFileSystem(NcaSectionType.Code, IntegrityCheckLevel.ErrorOnInvalid);
            Func<IFileSystem> romfs = null; long total = 0;
            if (bas.SectionExists(1) || upd != null && upd.SectionExists(1))
            {
                bool same = upd != null && P.PatchKeepsData(bas, upd);
                romfs = () => new RomFsFileSystem(upd != null && !same ? bas.OpenStorageWithPatch(upd, NcaSectionType.Data, IntegrityCheckLevel.ErrorOnInvalid) : bas.OpenStorage(NcaSectionType.Data, IntegrityCheckLevel.ErrorOnInvalid));
                total = Files(romfs());
            }
            var dlc = new List<(int Index, Func<IFileSystem> Fs, long Size)>(); long more = Files(code());
            foreach (var kv in g.Dlc)
            {
                Nca d = kv.Value.Data.Open(ks, tmp); Openable(ks, d, kv.Value);
                Func<IFileSystem> fs = () => new RomFsFileSystem(d.OpenStorage(NcaSectionType.Data, IntegrityCheckLevel.ErrorOnInvalid));
                dlc.Add(((int)(kv.Key - app - 0x1000), fs, Files(fs()))); more += dlc[^1].Size;
            }
            // The files' index and what the file system itself needs, beside the files. What an earlier unpacking of the game holds is given back
            long need = total + more + total / 100 + (32 << 20), old = made ? Size(Path.Combine(dst, "extract")) + Size(Path.Combine(dst, "aoc")) : 0;
            if (need + temp > free + old) throw new Fail(6, $"{need + temp - free - old}");

            began = true; File.WriteAllText(marker, "state=unpacking\n");
            Remove(Path.Combine(dst, "extract")); Remove(Path.Combine(dst, "aoc")); Remove(Path.Combine(dst, "translate"));
            foreach (string old_app in Directory.GetDirectories(dst, "*.app*")) Remove(old_app);   // made of the files before these (machlator/translate/nxpack.py)
            Directory.CreateDirectory(ex);
            var (name, display, _) = About(g, ks, ex);
            Log($"{app:x16} {name} {display}, base v{g.Base.Version}, update {(g.Update == null ? "none" : "v" + g.Update.Version)}, {g.Dlc.Count} DLC");
            Stage(S_CODE, name, Files(code()));
            P.Copy(code, Path.Combine(ex, "ExeFS"), null);
            foreach (DirectoryEntryEx e in code().EnumerateEntries("*", SearchOptions.RecurseSubdirectories))   // (it leaves out a file whose hash check failed)
                if (e.Type == DirectoryEntryType.File && new FileInfo(Path.Combine(ex, "ExeFS", e.FullPath.TrimStart('/'))) is var i && (!i.Exists || i.Length != e.Size)) throw new Fail(3, $"code module {e.Name}");
            Stage(S_FILES, name, total);
            Image(romfs, Path.Combine(ex, "RomFS.img"));
            foreach (var (index, fs, size) in dlc) { Stage(S_DLC, $"{index}", size); Image(fs, Path.Combine(dst, "aoc", $"{index}.img")); }
            File.WriteAllText(marker + ".part", $"title={app:X16}\nname={Clean(name)}\ndisplay={Clean(display)}\nversion={g.Newest.Version}\ndlc={dlc.Count}\nprograms={g.Newest.Programs}\nstate=unpacked\n");
            File.Move(marker + ".part", marker, true);
            ok = true;
            return dst;
        }
        finally
        {
            foreach (IDisposable d in g_open) d.Dispose(); g_open.Clear();
            try { Remove(tmp); if (!ok && began) Remove(dst); } catch (Exception x) when (x is IOException or UnauthorizedAccessException) { Log($"not removed: {x.Message}"); }
        }
    }
    static void Remove(string dir) { if (Directory.Exists(dir)) Directory.Delete(dir, true); }
    static long Size(string dir) { long n = 0; if (Directory.Exists(dir)) foreach (string f in Directory.EnumerateFiles(dir, "*", SearchOption.AllDirectories)) n += new FileInfo(f).Length; return n; }
    static bool Sparse(Nca n) { for (int i = 0; i < 4; i++) if (n.Header.IsSectionEnabled(i) && n.Header.GetFsHeader(i).ExistsSparseLayer()) return true; return false; }
    static long Files(IFileSystem fs) { long n = 0; foreach (DirectoryEntryEx e in fs.EnumerateEntries("*", SearchOptions.RecurseSubdirectories)) if (e.Type == DirectoryEntryType.File) n += e.Size; g_done = 0; return n; }
    static void Image(Func<IFileSystem> fs, string dst)
    {
        if (File.Exists(dst)) File.Delete(dst);
        P.WriteImage(fs, dst);
        if (!File.Exists(dst)) throw new Fail(3, Path.GetFileName(dst));   // (it writes none when a file fails its hash check, and lists the file in the log)
    }

    static readonly List<IDisposable> g_open = new List<IDisposable>();

    // ---- packages: an NSP / NSZ (PFS0) or the secure partition of an XCI / XCZ (HFS0), read by hand so that NCZ entries can be told apart ----
    class Entry { public string Name; public long Off, Size; public bool Ncz => Name.EndsWith(".ncz", StringComparison.OrdinalIgnoreCase); }
    class Dump : IDisposable
    {
        public string PathName; public SafeFileHandle H; public List<Entry> Entries;
        public void Dispose() => H?.Dispose();
        public static Dump Open(string path, KeySet ks)
        {
            var d = new Dump { PathName = path, H = File.OpenHandle(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite) };
            g_open.Add(d);
            if (Tag(d.H, 0) == "PFS0") d.Entries = Table(d.H, 0, 0x18);
            else
            {
                long card = Tag(d.H, 0x100) == "HEAD" ? 0 : Tag(d.H, 0x1100) == "HEAD" ? 0x1000 : throw new IOException("neither an NSP nor a cartridge image");   // 0x1000: an image with its key area in front
                Entry sec = Table(d.H, card + BitConverter.ToInt64(Rd(d.H, card + 0x130, 8)), 0x40).Find(e => e.Name == "secure") ?? throw new IOException("a cartridge image without a secure partition");
                d.Entries = Table(d.H, sec.Off, 0x40);
            }
            foreach (Entry e in d.Entries)
            {
                if (!e.Name.EndsWith(".tik", StringComparison.OrdinalIgnoreCase) || e.Size < 0x2c0) continue;
                byte[] t = Rd(d.H, e.Off, 0x2c0);
                if (t[0x281] != 0) { Log($"{e.Name}: a personalized ticket; its title key must come from title.keys"); continue; }
                ks.ExternalKeySet.Add(new RightsId(t.AsSpan(0x2a0, 0x10)), new AccessKey(t.AsSpan(0x180, 0x10))).ThrowIfFailure();
            }
            return d;
        }
        static string Tag(SafeFileHandle h, long at) => at + 4 <= RandomAccess.GetLength(h) ? Encoding.ASCII.GetString(Rd(h, at, 4)) : "";
        static List<Entry> Table(SafeFileHandle h, long at, int esize)
        {
            byte[] hd = Rd(h, at, 16); string mg = Encoding.ASCII.GetString(hd, 0, 4); long size = RandomAccess.GetLength(h);
            if (mg != "PFS0" && mg != "HFS0") throw new IOException("a damaged package: no file table");
            int n = BitConverter.ToInt32(hd, 4), st = BitConverter.ToInt32(hd, 8);
            if (n < 0 || n > 4096 || st < 0 || st > 1 << 20) throw new IOException("a damaged package: its file table makes no sense");
            byte[] ent = Rd(h, at + 16, n * esize), strs = Rd(h, at + 16 + n * esize, st);
            long data = at + 16 + n * esize + st; var l = new List<Entry>();
            for (int i = 0; i < n; i++)
            {
                long off = BitConverter.ToInt64(ent, i * esize), len = BitConverter.ToInt64(ent, i * esize + 8); int no = BitConverter.ToInt32(ent, i * esize + 16);
                if (no < 0 || no >= st || off < 0 || len < 0 || off > size - data || len > size - data - off) throw new IOException("the file is cut short: copy it again");
                int z = Array.IndexOf(strs, (byte)0, no);   // (older NSZ writers left out the last name's end)
                l.Add(new Entry { Name = Encoding.UTF8.GetString(strs, no, (z < 0 ? st : z) - no), Off = data + off, Size = len });
            }
            return l;
        }
        // The content metas (.cnmt in each Meta NCA): what each package is, and its NCAs by content type
        public IEnumerable<Pkg> Packages(KeySet ks)
        {
            var byId = new Dictionary<string, Entry>(StringComparer.OrdinalIgnoreCase); int metas = 0;
            foreach (Entry e in Entries) if (e.Name.IndexOf('.') == 32) byId[e.Name.Substring(0, 32)] = e;
            foreach (Entry e in Entries)
            {
                if (!e.Name.EndsWith(".cnmt.nca", StringComparison.OrdinalIgnoreCase) && !e.Name.EndsWith(".cnmt.ncz", StringComparison.OrdinalIgnoreCase)) continue;
                IFileSystem fs = new Content(this, e).Open(ks, null).OpenFileSystem(0, IntegrityCheckLevel.ErrorOnInvalid);
                foreach (DirectoryEntryEx c in fs.EnumerateEntries("*.cnmt", SearchOptions.Default))
                {
                    byte[] b = ReadAll(fs, c.FullPath); metas++;
                    var p = new Pkg { Dump = this, Tid = BitConverter.ToUInt64(b, 0), Version = BitConverter.ToUInt32(b, 8), Type = b[0xc] };
                    int ext = BitConverter.ToUInt16(b, 0xe), cnt = BitConverter.ToUInt16(b, 0x10), first = 256;
                    p.App = p.Type == 0x81 ? p.Tid - 0x800 : p.Type == 0x82 && ext >= 8 ? BitConverter.ToUInt64(b, 0x20) : p.Tid;   // an add-on's meta names its application
                    for (int i = 0; i < cnt; i++)
                    {
                        int r = 0x20 + ext + i * 0x38; if (r + 0x38 > b.Length) break;
                        int type = b[r + 0x36], program = b[r + 0x37];
                        if (!byId.TryGetValue(Convert.ToHexString(b, r + 0x20, 16), out Entry ce)) continue;
                        if (type == 1) { p.Programs++; if (program < first) { first = program; p.Program = new Content(this, ce); } }   // several programs: the application's own is the lowest
                        else if (type == 2) p.Data = new Content(this, ce);
                        else if (type == 3 && (p.Control == null || program == 0)) p.Control = new Content(this, ce);
                    }
                    yield return p;
                }
            }
            if (metas == 0) throw new IOException("the package has no content meta");
        }
    }
    class Pkg { public Dump Dump; public ulong Tid, App; public uint Version; public int Type, Programs; public Content Program, Data, Control; }

    // One NCA of a package: plain, or NCZ (block: read in place; solid: decompressed, to memory when small, else to a file)
    class Content
    {
        readonly Dump d; readonly Entry e; readonly Ncz z;
        public Content(Dump d, Entry e) { this.d = d; this.e = e; if (e.Ncz) z = Ncz.Read(d.H, e.Off, e.Size); }
        public long NcaSize => z == null ? e.Size : z.NcaSize;
        public long TempNeed => z != null && z.Blocks == null && z.NcaSize > Small ? z.NcaSize : 0;
        const long Small = 64 << 20;
        // headers: enough to see which keys it needs; an NCZ keeps the NCA's first 0x4000 bytes as they were
        public Nca Open(KeySet ks, string tmp, bool headers = false)
        {
            Stream s;
            if (z == null) s = new Slice(d.H, e.Off, e.Size);
            else if (headers) s = new MemoryStream(z.Head);
            else if (z.Blocks != null) s = new NczBlocks(d.H, e.Off, z);
            else if (z.NcaSize <= Small) { var ms = new MemoryStream((int)z.NcaSize); z.Solid(d.H, e.Off, e.Size, ms); s = ms; }
            else
            {
                string p = Path.Combine(tmp ?? throw new IOException("no folder for a solid NCZ"), Path.GetFileNameWithoutExtension(e.Name) + ".nca");
                Directory.CreateDirectory(tmp);
                Stage(S_DECOMPRESS, Path.GetFileName(d.PathName), z.NcaSize);
                using (var o = new FileStream(p, FileMode.Create, FileAccess.Write, FileShare.Read, 1 << 20)) z.Solid(d.H, e.Off, e.Size, o);
                var h = File.OpenHandle(p, FileMode.Open, FileAccess.Read, FileShare.Read); g_open.Add(h);
                s = new Slice(h, 0, z.NcaSize);
            }
            return new Nca(ks, new StreamStorage(new Counted(s), false));
        }
    }

    static byte[] Rd(SafeFileHandle h, long off, int n)
    {
        byte[] b = new byte[n]; int got = 0;
        while (got < n) { int r = RandomAccess.Read(h, b.AsSpan(got), off + got); if (r <= 0) throw new EndOfStreamException("the file is cut short: copy it again"); got += r; }
        return b;
    }

    // ---- NCZ (nsz): the NCA's first 0x4000 bytes as they are, NCZSECTN (sections with their AES-CTR key and counter), then NCZBLOCK + blocks, or one zstd stream ----
    class Ncz
    {
        public const int HEAD = 0x4000;
        public struct Sec { public long Off, Size; public int Crypto; public byte[] Key, Ctr; }
        public byte[] Head; public List<Sec> Secs = new List<Sec>(); public long DataAt;   // DataAt: from the entry's start
        public int BlockSize; public long BlockTotal; public uint[] Blocks; public long[] BlockAt;
        public long NcaSize;
        public static Ncz Read(SafeFileHandle h, long at, long size)
        {
            var z = new Ncz { Head = Rd(h, at, HEAD) };
            byte[] sh = Rd(h, at + HEAD, 16);
            if (Encoding.ASCII.GetString(sh, 0, 8) != "NCZSECTN") throw new IOException("a damaged NCZ (no NCZSECTN)");
            long n = BitConverter.ToInt64(sh, 8); if (n < 0 || n > 64) throw new IOException("a damaged NCZ (its section table)");
            byte[] t = Rd(h, at + HEAD + 16, (int)n * 0x40);
            for (int i = 0; i < n; i++)
                z.Secs.Add(new Sec { Off = BitConverter.ToInt64(t, i * 0x40), Size = BitConverter.ToInt64(t, i * 0x40 + 8), Crypto = (int)BitConverter.ToInt64(t, i * 0x40 + 16),
                                     Key = t.AsSpan(i * 0x40 + 32, 16).ToArray(), Ctr = t.AsSpan(i * 0x40 + 48, 16).ToArray() });
            long pos = HEAD + 16 + n * 0x40;
            byte[] bh = pos + 24 <= size ? Rd(h, at + pos, 24) : new byte[24];
            if (Encoding.ASCII.GetString(bh, 0, 8) == "NCZBLOCK")
            {
                int exp = bh[11]; uint nb = BitConverter.ToUInt32(bh, 12);
                if (exp < 14 || exp > 30 || nb > 1u << 24) throw new IOException("a damaged NCZ (its block table)");
                z.BlockSize = 1 << exp; z.BlockTotal = BitConverter.ToInt64(bh, 16);
                byte[] sz = Rd(h, at + pos + 24, (int)nb * 4);
                z.Blocks = new uint[nb]; z.BlockAt = new long[nb];
                long o = pos + 24 + nb * 4L;
                for (int i = 0; i < nb; i++) { z.Blocks[i] = BitConverter.ToUInt32(sz, i * 4); z.BlockAt[i] = o; o += z.Blocks[i]; }
                z.NcaSize = HEAD + z.BlockTotal; z.DataAt = pos + 24 + nb * 4L;
            }
            else
            {
                z.DataAt = pos; long end = HEAD;
                foreach (Sec s in z.Secs) end = Math.Max(end, s.Off + s.Size);
                z.NcaSize = end;
            }
            return z;
        }
        // AES-128-CTR over buf, which holds the NCA's bytes from ncaOff on: the counter is the section's first 8 bytes, then the NCA offset / 16 (big-endian)
        public void Crypt(Span<byte> buf, long ncaOff)
        {
            foreach (Sec s in Secs)
            {
                if (s.Crypto != 3 && s.Crypto != 4) continue;
                long a = Math.Max(ncaOff, Math.Max(s.Off, HEAD)), b = Math.Min(ncaOff + buf.Length, s.Off + s.Size);
                if (a < b) CtrXor(s.Key, s.Ctr, a, buf.Slice((int)(a - ncaOff), (int)(b - a)));
            }
        }
        static Aes g_aes; static byte[] g_key, g_ks;
        static void CtrXor(byte[] key, byte[] ctr, long off, Span<byte> data)
        {
            g_aes ??= Aes.Create();
            if (g_key == null || !g_key.AsSpan().SequenceEqual(key)) { g_aes.Key = key; g_key = (byte[])key.Clone(); }
            long first = off & ~15L; int skip = (int)(off - first), nblk = (skip + data.Length + 15) / 16;
            if (g_ks == null || g_ks.Length < nblk * 16) g_ks = new byte[Math.Max(nblk * 16, 1 << 20)];
            Span<byte> ks = g_ks.AsSpan(0, nblk * 16);
            for (int i = 0; i < nblk; i++)
            {
                ctr.AsSpan(0, 8).CopyTo(ks.Slice(i * 16, 8));
                System.Buffers.Binary.BinaryPrimitives.WriteInt64BigEndian(ks.Slice(i * 16 + 8, 8), (first >> 4) + i);
            }
            g_aes.EncryptEcb(ks, ks, PaddingMode.None);
            ReadOnlySpan<byte> k = ks.Slice(skip, data.Length);
            for (int i = 0; i < data.Length; i++) data[i] ^= k[i];
        }
        // A solid NCZ as its NCA, written to o. (What it holds is checked by the NCA's own hashes as it is read.)
        public void Solid(SafeFileHandle h, long at, long size, Stream o)
        {
            o.Write(Head); long pos = HEAD; byte[] buf = new byte[4 << 20];
            using var zs = new ZstdSharp.DecompressionStream(new Slice(h, at + DataAt, size - DataAt));
            while (pos < NcaSize)
            {
                Check();
                int want = (int)Math.Min(buf.Length, NcaSize - pos), got = 0;
                while (got < want) { int r = zs.Read(buf, got, want - got); if (r <= 0) break; got += r; }
                if (got == 0) throw new Fail(3, "a compressed package ends early");
                Crypt(buf.AsSpan(0, got), pos);
                o.Write(buf, 0, got); pos += got; Moved(got);
            }
        }
    }

    // ---- read-only streams ----
    abstract class ReadStream : Stream
    {
        protected long pos;
        public override bool CanRead => true; public override bool CanSeek => true; public override bool CanWrite => false;
        public override long Position { get => pos; set => pos = value; }
        public override int Read(byte[] b, int o, int n) => Read(b.AsSpan(o, n));
        public override long Seek(long o, SeekOrigin w) => pos = w == SeekOrigin.Begin ? o : w == SeekOrigin.Current ? pos + o : Length + o;
        public override void Flush() { }
        public override void SetLength(long v) => throw new NotSupportedException();
        public override void Write(byte[] b, int o, int n) => throw new NotSupportedException();
    }
    class Slice : ReadStream   // a part of a file
    {
        readonly SafeFileHandle h; readonly long at, len;
        public Slice(SafeFileHandle h, long at, long len) { this.h = h; this.at = at; this.len = len; }
        public override long Length => len;
        public override int Read(Span<byte> b)
        {
            long left = len - pos; if (left <= 0) return 0;
            int r = RandomAccess.Read(h, b.Slice(0, (int)Math.Min(b.Length, left)), at + pos); pos += r; return r;
        }
    }
    class Counted : ReadStream   // what is read moves the progress, and the player's Stop ends it here
    {
        readonly Stream s;
        public Counted(Stream s) { this.s = s; }
        public override long Length => s.Length;
        public override int Read(Span<byte> b) { Check(); s.Position = pos; int r = s.Read(b); pos += r; Moved(r); return r; }
    }
    class NczBlocks : ReadStream   // a block-compressed NCZ as its NCA; the last 8 blocks are kept
    {
        readonly SafeFileHandle h; readonly long at; readonly Ncz z; readonly ZstdSharp.Decompressor dec = new ZstdSharp.Decompressor();
        readonly int[] cid = { -1, -1, -1, -1, -1, -1, -1, -1 }; readonly byte[][] cbuf = new byte[8][]; int next;
        public NczBlocks(SafeFileHandle h, long at, Ncz z) { this.h = h; this.at = at; this.z = z; }
        public override long Length => z.NcaSize;
        public override int Read(Span<byte> dst)
        {
            long start = pos; int total = (int)Math.Min(dst.Length, Math.Max(0, Length - pos)), w = 0;
            while (w < total)
            {
                long p = pos + w;
                if (p < Ncz.HEAD) { int n = (int)Math.Min(total - w, Ncz.HEAD - p); z.Head.AsSpan((int)p, n).CopyTo(dst.Slice(w)); w += n; continue; }
                long q = p - Ncz.HEAD; int bi = (int)(q / z.BlockSize), bo = (int)(q % z.BlockSize);
                byte[] blk = Block(bi); int m = Math.Min(total - w, blk.Length - bo);
                if (m <= 0) throw new Fail(3, "a compressed block came out short");
                blk.AsSpan(bo, m).CopyTo(dst.Slice(w)); w += m;
            }
            if (start + total > Ncz.HEAD) { long a = Math.Max(start, Ncz.HEAD); z.Crypt(dst.Slice((int)(a - start), (int)(start + total - a)), a); }   // encrypted again, as the NCA has it
            pos += total; return total;
        }
        byte[] Block(int i)
        {
            for (int k = 0; k < 8; k++) if (cid[k] == i) return cbuf[k];
            if (i >= z.Blocks.Length) throw new Fail(3, "past the last compressed block");
            int want = i < z.Blocks.Length - 1 ? z.BlockSize : (int)(z.BlockTotal - (long)z.BlockSize * i);
            byte[] c = Rd(h, at + z.BlockAt[i], (int)z.Blocks[i]), o = c;   // a block that did not shrink is stored as it is
            if (c.Length < want) { o = new byte[want]; int got = dec.Unwrap(c, o); if (got != want) throw new Fail(3, "a compressed block came out short"); }
            int s = next; next = (next + 1) % 8; cid[s] = i; cbuf[s] = o; return o;
        }
    }
}
