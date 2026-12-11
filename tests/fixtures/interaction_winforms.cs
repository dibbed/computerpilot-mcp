using System;
using System.Drawing;
using System.IO;
using System.Windows.Forms;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 2) throw new ArgumentException("Title and output path required");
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
            Application.Run(form);
        }
    }
}
