using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Automation;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 2) throw new ArgumentException("Title and event path required");
        string[] labels = {"ذخیره", "می‌روم", "ميروم", "Straße", "STRASSE", "a\u0301", "á", "حَرَکَت", "Save", "Save"};
        var app = new Application();
        var window = new Window { Title=args[0], Width=850, Height=600, ShowInTaskbar=false };
        var grid = new UniformGrid { Rows=5, Columns=2 };
        for (int groupIndex=0; groupIndex<10; groupIndex++) {
            var group = new GroupBox { Header="Group " + groupIndex };
            AutomationProperties.SetAutomationId(group, "group-" + groupIndex);
            var panel = new UniformGrid { Rows=2, Columns=5 };
            for (int rowIndex=0; rowIndex<10; rowIndex++) {
                int g=groupIndex, r=rowIndex;
                var button = new Button { Content=labels[r], IsEnabled=r!=9 };
                AutomationProperties.SetName(button, labels[r]);
                AutomationProperties.SetAutomationId(button, "row-" + r);
                button.Click += (sender,e) => File.AppendAllText(args[1], g+":"+r+"\n");
                panel.Children.Add(button);
            }
            group.Content=panel;
            grid.Children.Add(group);
        }
        var root = new DockPanel();
        var result = new TextBlock { Text="Waiting" };
        AutomationProperties.SetAutomationId(result, "result");
        DockPanel.SetDock(result, Dock.Bottom);
        root.Children.Add(result);
        root.Children.Add(grid);
        window.Content=root;
        foreach (GroupBox group in grid.Children) {
            foreach (Button button in ((UniformGrid)group.Content).Children) {
                button.Click += (sender,e) => result.Text="Done";
            }
        }
        app.Run(window);
    }
}
