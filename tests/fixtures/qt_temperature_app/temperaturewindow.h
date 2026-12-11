#ifndef TEMPERATUREWINDOW_H
#define TEMPERATUREWINDOW_H

#include <QWidget>

class QLineEdit;
class QLabel;
class QPushButton;

class TemperatureWindow : public QWidget {
    Q_OBJECT
public:
    TemperatureWindow();
private slots:
    void convert();
private:
    QLineEdit *input;
    QPushButton *convertButton;
    QLabel *output;
};

#endif
