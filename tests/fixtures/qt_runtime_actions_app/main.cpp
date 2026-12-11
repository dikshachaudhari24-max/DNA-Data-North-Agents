#include <QApplication>
#include "actionwindow.h"
int main(int argc, char *argv[]) { QApplication app(argc, argv); ActionWindow window; window.show(); return app.exec(); }
