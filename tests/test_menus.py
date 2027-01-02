import unittest
from gi.repository import GLib
from omaamp.menus import Item, Section, Submenu, build


class MenuTests(unittest.TestCase):
    def test_native_state_and_callback(self):
        calls = []
        model, group = build([Item("Show", lambda: calls.append(1), True, accel="<Alt>a")])
        action = group.lookup_action(group.list_actions()[0])
        self.assertTrue(action.get_state().unpack())
        self.assertEqual(model.get_item_attribute_value(0, "accel", None).unpack(), "<Alt>a")
        action.activate(None)
        self.assertFalse(calls)
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        self.assertEqual(calls, [1])

    def test_radio_group_and_sections(self):
        model, group = build([Section("", [Submenu("Pick", [Item(x, lambda: None, x == "B", "choice") for x in "AB"])])])
        self.assertEqual(len(group.list_actions()), 1)
        choices = model.get_item_link(0,"section").get_item_link(0,"submenu")
        self.assertEqual(choices.get_n_items(), 2)
        action = group.lookup_action(group.list_actions()[0])
        self.assertEqual(action.get_state(), choices.get_item_attribute_value(1,"target",None))


def labels(model):
    """Every label in a menu, at any depth."""
    from gi.repository import Gio

    out = []
    for i in range(model.get_n_items()):
        label = model.get_item_attribute_value(i, "label", None)
        out += [label.unpack()] if label else []
        for link in (Gio.MENU_LINK_SECTION, Gio.MENU_LINK_SUBMENU):
            inner = model.get_item_link(i, link)
            out += labels(inner) if inner else []
    return out


class EveryMenu(unittest.TestCase):
    """The menus the player really shows, as it builds them."""

    def test_all_of_them_open(self):
        from unittest import mock

        from gi.repository import Gtk
        from omaamp import host, menu_items
        from window import build as player

        app = player()
        for mac in (False, True):
            for scene in ("bars", "tide", "rock", "off"):
                app.prefs["viz_mode"] = scene
                with self.subTest(mac=mac, scene=scene), mock.patch.object(host, "MAC", mac):
                    main, _ = build(menu_items.application(app, lambda: None))
                    Gtk.PopoverMenu.new_from_model(main)
                    self.assertLessEqual({"View", "Scene", "Colours", "Bling", "Quit and stop music"}, set(labels(main)))
                    self.assertEqual("Restart cliamp engine" in labels(main), not mac)
                    build(menu_items.visualizer(app))
                    build(menu_items.room_question(app))

    def test_dividers_work_at_any_depth(self):
        def item(name):
            return Item(name, lambda: None)

        model, _ = build([item("a"), None, Submenu("more", [item("b"), None, item("c"), None])])
        self.assertEqual(labels(model), ["a", "more", "b", "c"])
