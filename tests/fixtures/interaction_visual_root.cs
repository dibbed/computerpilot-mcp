using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

internal sealed class PaintedForm : Form {
    private readonly string output;
    private readonly Label result;
    private bool armed;
    private int hits;
    protected override bool ShowWithoutActivation { get { return true; } }

    public PaintedForm(string title, string path) {
        Text = title; output = path;
        ClientSize = new Size(640, 280);
        TopMost = true;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.CenterScreen;
        result = new Label { Name = "FixtureResult", Text = "Waiting", Location = new Point(20, 200), Width = 400 };
        Controls.Add(result);
    }

    protected override void OnPaint(PaintEventArgs e) {
        base.OnPaint(e);
        using (var font = new Font("Arial", 27, FontStyle.Regular)) {
            e.Graphics.DrawString("APPLY FIXTURE", font, Brushes.Black, new PointF(30, 45));
        }
    }

    // A genuine custom-drawn client control with a scoped native mouse-message
    // handler. Never captures or moves the physical mouse.
    protected override void WndProc(ref Message m) {
        if (m.Msg == 0x0201 || m.Msg == 0x0202) {
            long l = m.LParam.ToInt64();
            int x = (int)(l & 0xffff), y = (int)((l >> 16) & 0xffff);
            bool inside = x >= 20 && x <= 360 && y >= 35 && y <= 110;
            if (m.Msg == 0x0201) armed = inside;
            else {
                if (inside && armed) {
                    hits++;
                    File.AppendAllText(output, "hit\n");
                    result.Text = "Applied";
                }
                armed = false;
            }
            m.Result = IntPtr.Zero;
            return;
        }
        if (m.Msg == 0x001f) armed = false;
        base.WndProc(ref m);
    }
}
internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        using (var form = new PaintedForm(args[0],args[1])) Application.Run(form);
    }
}
