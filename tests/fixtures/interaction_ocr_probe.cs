using System;
using System.IO;
using System.Linq;
using Windows.Globalization;
using Windows.Graphics.Imaging;
using Windows.Media.Ocr;
internal static class Probe {
    static void Stage(string name) { Console.Error.WriteLine("CP_OCR_STAGE:" + name); }
    [STAThread]
    static int Main() {
        try {
            Stage("input");
            var bytes = Convert.FromBase64String(Console.In.ReadToEnd());
            if (bytes.Length > 1024 * 1024) return 2;
            Stage("stream");
            using (var memory = new MemoryStream(bytes, false))
            using (var stream = memory.AsRandomAccessStream()) {
                Stage("decode");
                var decoder = BitmapDecoder.CreateAsync(stream).AsTask().GetAwaiter().GetResult();
                using (var bitmap = decoder.GetSoftwareBitmapAsync().AsTask().GetAwaiter().GetResult()) {
                    Stage("engine");
                    var engine = OcrEngine.TryCreateFromLanguage(new Language("en-US"));
                    if (engine == null) return 3;
                    Stage("recognize");
                    var result = engine.RecognizeAsync(bitmap).AsTask().GetAwaiter().GetResult();
                    int matches = result.Lines.Count(line => line.Text.Trim().Equals("APPLY FIXTURE", StringComparison.OrdinalIgnoreCase));
                    Stage("complete");
                    Console.WriteLine(matches);
                    return matches == 1 ? 0 : 4;
                }
            }
        } catch (Exception ex) {
            Console.Error.WriteLine("CP_OCR_ERROR:" + ex.GetType().Name);
            return 5;
        }
    }
}
