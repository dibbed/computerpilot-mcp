using System;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Automation;

internal static class Fixture {
    [STAThread]
    private static void Main(string[] args) {
        if (args.Length != 2) throw new ArgumentException("Title and event path required");
        var app = new Application();
        var window = new Window { Title = args[0], Width = 480, Height = 450, ShowInTaskbar = false };
        var stack = new StackPanel { Margin = new Thickness(15) };
        var check = new CheckBox { Content = "Fixture choice", Margin = new Thickness(0,0,0,12) };
        AutomationProperties.SetAutomationId(check, "fixture-check");
        AutomationProperties.SetName(check, "Fixture choice");
        var list = new ListBox { Height = 100 };
        var first = new ListBoxItem { Content = "First fixture" };
        var second = new ListBoxItem { Content = "Second fixture" };
        AutomationProperties.SetAutomationId(first, "fixture-first");
        AutomationProperties.SetAutomationId(second, "fixture-second");
        AutomationProperties.SetName(second, "Second fixture");
        list.Items.Add(first);
        list.Items.Add(second);
        list.SelectedIndex = 0;
        var tree = new TreeView { Height = 140 };
        var parent = new TreeViewItem { Header = "Fixture parent" };
        AutomationProperties.SetAutomationId(parent, "fixture-parent");
        AutomationProperties.SetName(parent, "Fixture parent");
        parent.Items.Add(new TreeViewItem { Header = "Fixture child" });
        tree.Items.Add(parent);
        check.Checked += (sender, e) => File.AppendAllText(args[1], "toggle:True\n");
        check.Unchecked += (sender, e) => File.AppendAllText(args[1], "toggle:False\n");
        list.SelectionChanged += (sender, e) => File.AppendAllText(args[1], "select:" + ((ListBoxItem)list.SelectedItem).Content + "\n");
        parent.Expanded += (sender, e) => File.AppendAllText(args[1], "expand:Fixture parent\n");
        parent.Collapsed += (sender, e) => File.AppendAllText(args[1], "collapse:Fixture parent\n");
        stack.Children.Add(check);
        stack.Children.Add(list);
        stack.Children.Add(tree);
        window.Content = stack;
        app.Run(window);
    }
}
