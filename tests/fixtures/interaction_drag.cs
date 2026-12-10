using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 2) throw new ArgumentException("Title and effect path required");
        using (var form = new Form()) {
            form.Text = args[0];
            form.Size = new Size(420, 230);
            form.StartPosition = FormStartPosition.CenterScreen;
            form.ShowInTaskbar = false;
            var source = new Button { Name = "DragSource", Text = "Drag source", Location = new Point(20, 35), Size = new Size(120, 55) };
            var destination = new Button { Name = "DragDestination", Text = "Drop destination", Location = new Point(250, 35), Size = new Size(120, 55) };
            var status = new Label { Name = "DragStatus", Text = "Waiting", Location = new Point(20, 125), Width = 350 };
            bool held = false, moved = false;
            source.MouseDown += (sender, e) => {
                if (e.Button != MouseButtons.Left) return;
                held = true;
                moved = false;
                source.Capture = true;
            };
            source.MouseMove += (sender, e) => {
                if (held && !source.ClientRectangle.Contains(e.Location)) moved = true;
            };
            source.MouseUp += (sender, e) => {
                bool accepted = held && moved && e.Button == MouseButtons.Left
                    && destination.RectangleToScreen(destination.ClientRectangle).Contains(source.PointToScreen(e.Location));
                held = false;
                source.Capture = false;
                if (!accepted) return;
                File.AppendAllText(args[1], "drag-verified" + Environment.NewLine);
                status.Text = "Drag verified";
            };
            form.Controls.Add(source);
            form.Controls.Add(destination);
            form.Controls.Add(status);
            Application.Run(form);
        }
    }
}
