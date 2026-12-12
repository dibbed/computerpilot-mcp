using System;
using System.IO;
using System.Drawing;
using System.Windows.Forms;

internal sealed class GenericWindow : Form {
    protected override bool ShowWithoutActivation { get { return true; } }
}

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 3) throw new ArgumentException("Title, event file, layout");
        using (var form = new GenericWindow()) {
            form.Text = args[0];
            form.Size = new Size(480, 300);
            form.ShowInTaskbar = false;
            var settings = new Button { Text = "Open settings", Width = 160 };
            var editor = new TextBox { AccessibleName = "Generic editor", Width = 250 };
            var submit = new Button { Text = "Submit content", Width = 160 };
            var view = new Label { Text = "Home visible", Width = 250 };
            var panel = new FlowLayoutPanel { Dock = DockStyle.Fill, FlowDirection = FlowDirection.TopDown };
            settings.Click += (sender, e) => {
                view.Text = "Settings visible";
                File.AppendAllText(args[1], "settings\n");
            };
            editor.TextChanged += (sender, e) => File.AppendAllText(args[1], "edit:" + editor.Text + "\n");
            submit.Click += (sender, e) => File.AppendAllText(args[1], "submit\n");
            if (args[2] == "changed") {
                panel.Padding = new Padding(30);
                panel.Controls.Add(submit);
                panel.Controls.Add(editor);
                panel.Controls.Add(view);
                panel.Controls.Add(settings);
            } else {
                panel.Controls.Add(settings);
                panel.Controls.Add(view);
                panel.Controls.Add(editor);
                panel.Controls.Add(submit);
            }
            form.Controls.Add(panel);
            Application.Run(form);
        }
    }
}
