// One local utterance per process. No audio files, remote calls or persistent history.
using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Speech.Recognition;
using System.Speech.Synthesis;
using System.Text;
using System.Threading;

[assembly: AssemblyCompany("yln20201314")]
[assembly: AssemblyCopyright("© yln20201314 · Elaina Voice Input")]
[assembly: AssemblyTitle("Elaina Voice Input")]
[assembly: AssemblyVersion("1.0.0.0")]

internal static class VoiceInput
{
    // The only accepted microphone request is the exact, single --listen argument.
    [STAThread]
    public static int Main(string[] args)
    {
        if (args.Length != 1 ||
            (args[0] != "--listen" && args[0] != "--check" && args[0] != "--self-test"))
            return 2;

        using (var timeout = new Timer(delegate { Environment.Exit(7); }, null, 15000, Timeout.Infinite))
        {
            try { return Run(args[0]); }
            catch (Exception) { return 4; } // Never print exception metadata or private input.
        }
    }

    private static int Run(string mode)
    {
        RecognizerInfo chinese = null;
        foreach (var recognizer in SpeechRecognitionEngine.InstalledRecognizers())
        {
            if (recognizer.Culture.Name == "zh-CN") { chinese = recognizer; break; }
        }
        if (chinese == null) return 3;
        using (var engine = new SpeechRecognitionEngine(chinese))
        using (var testWave = new MemoryStream())
        {
            engine.LoadGrammar(new DictationGrammar());
            if (mode == "--check") return 0;
            engine.BabbleTimeout = TimeSpan.FromSeconds(4);
            engine.EndSilenceTimeout = TimeSpan.FromMilliseconds(850);
            engine.EndSilenceTimeoutAmbiguous = TimeSpan.FromMilliseconds(1250);
            if (mode == "--self-test")
            {
                // Exercise actual dictation using only an in-memory synthetic Mandarin wave.
                using (var speaker = new SpeechSynthesizer())
                {
                    var voices = speaker.GetInstalledVoices(CultureInfo.GetCultureInfo("zh-CN"));
                    if (voices.Count == 0) return 8;
                    speaker.SelectVoice(voices[0].VoiceInfo.Name);
                    speaker.SetOutputToWaveStream(testWave);
                    speaker.Speak("今天天气很好。");
                    speaker.SetOutputToNull();
                }
                testWave.Position = 0;
                engine.SetInputToWaveStream(testWave);
            }
            else
            {
                try { engine.SetInputToDefaultAudioDevice(); }
                catch (Exception) { return 5; }
            }
            var result = engine.Recognize(TimeSpan.FromSeconds(6));
            engine.SetInputToNull();
            if (result == null || String.IsNullOrWhiteSpace(result.Text)) return 6;
            var bytes = new UTF8Encoding(false).GetBytes(result.Text);
            using (var stream = Console.OpenStandardOutput())
                stream.Write(bytes, 0, bytes.Length);
            return 0;
        }
    }
}
