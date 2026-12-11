using System;
using System.Drawing;
using System.Windows.Forms;

internal sealed class PaintedCanvas : Control {
    protected override void OnPaint(PaintEventArgs e) {
        e.Graphics.Clear(Color.White);
        using (var font = new Font("Arial", 27, FontStyle.Regular)) {
            e.Graphics.DrawString("APPLY FIXTURE", font, Brushes.Black, new PointF(30, 45));
        }
    }
}
internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        using (var form = new Form()) {
            form.Text = args[0];
            form.ClientSize = new Size(640, 320);
            form.ShowInTaskbar = false;
            form.StartPosition = FormStartPosition.CenterScreen;
            var canvas = new PaintedCanvas { Location = new Point(0,0), Size = new Size(600,180) };
            var edit = new TextBox { Name = "PrivateDraft", AccessibleName = "Draft", Text = "PRIVATE DRAFT",
                Location = new Point(10,190), Width = 580, Font = new Font("Arial", 27) };
            form.Controls.Add(canvas);
            form.Controls.Add(edit);
            Application.Run(form);
        }
    }
}
