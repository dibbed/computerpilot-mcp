using System;
using System.Drawing;
using System.IO;
using System.Globalization;
using System.Text;
using System.Windows.Forms;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 2 && args.Length != 3) throw new ArgumentException("Title, output path and optional state path required");
        using (var form = new Form()) {
            form.Text = args[0];
            form.Size = new Size(360, 200);
            form.ShowInTaskbar = false;
            form.StartPosition = FormStartPosition.CenterScreen;
            var input = new TextBox { Name = "FixtureInput", AccessibleName = "Fixture input",
                Location = new Point(20, 20), Width = 280 };
            var button = new Button { Name = "FixtureApply", Text = "Apply fixture",
                Location = new Point(20, 60), Width = 150 };
            var status = new Label { Name = "FixtureStatus", Text = "Waiting", Location = new Point(20, 100), Width = 280 };
            button.Click += (sender, e) => {
                File.WriteAllText(args[1], input.Text);
                status.Text = "Applied: " + input.Text;
            };
            form.Controls.Add(input);
            form.Controls.Add(button);
            form.Controls.Add(status);
            if (args.Length == 3) {
                // Synthetic formal keyboard oracle. Keep the normal two-argument
                // fixture unchanged and never call Activate or force focus.
                int revision = 0;
                Action publishState = () => {
                    string staged = args[2] + ".next";
                    File.WriteAllText(staged, revision.ToString(CultureInfo.InvariantCulture) + "\n" + input.Text,
                        new UTF8Encoding(false));
                    if (File.Exists(args[2])) File.Replace(staged, args[2], null);
                    else File.Move(staged, args[2]);
                };
                publishState();
                input.TextChanged += (sender, e) => {
                    revision++;
                    publishState();
                };
            }
            Application.Run(form);
        }
    }
}
