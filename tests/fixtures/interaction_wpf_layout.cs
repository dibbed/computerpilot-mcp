using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Input;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 3) throw new ArgumentException("Title, output, layout required");
        var app = new Application();
        var window = new Window { Title = args[0], Width = 480, Height = 350, ShowInTaskbar = false, ShowActivated = false };
        var stack = new StackPanel { Margin = new Thickness(args[2] == "changed" ? 40 : 10) };
        var input = new TextBox { Height = 30 };
        var button = new Button { Content = "Apply fixture", Height = 35 };
        var status = new TextBlock { Text = "Waiting" };
        AutomationProperties.SetAutomationId(input, "draft");
        AutomationProperties.SetName(input, "Fixture input");
        AutomationProperties.SetAutomationId(button, "apply");
        AutomationProperties.SetName(button, "Apply fixture");
        AutomationProperties.SetAutomationId(status, "status");
        var clock=Stopwatch.StartNew();
        Action<string> trace=kind => File.AppendAllText(args[1]+".trace",
            clock.ElapsedTicks.ToString()+" "+kind+" "+window.IsActive+"\n");
        window.PreviewMouseDown += (sender,e) => trace("mouse-down");
        window.PreviewMouseUp += (sender,e) => trace("mouse-up");
        window.PreviewKeyDown += (sender,e) => trace("key-down");
        window.PreviewKeyUp += (sender,e) => trace("key-up");
        int clicks=0;
        button.Click += (sender,e) => {
            trace("click");
            ++clicks;
            File.AppendAllText(args[1], input.Text + "\n");
            status.Text = "Applied[" + clicks.ToString() + "]: " + input.Text;
        };
        if (args[2] == "changed") {
            stack.Children.Add(new TextBlock { Text = "Revised layout" });
            stack.Children.Add(status);
            stack.Children.Add(button);
            stack.Children.Add(input);
        } else {
            stack.Children.Add(input);
            stack.Children.Add(button);
            stack.Children.Add(status);
        }
        window.Content = stack;
        app.Run(window);
    }
}
